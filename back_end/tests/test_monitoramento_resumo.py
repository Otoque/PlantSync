"""Diagnóstico temporal e resumo público sem detalhes operacionais indevidos."""
from datetime import datetime, timedelta, timezone
import importlib.util
import io
from ipaddress import IPv4Network
import json
from pathlib import Path
import threading
from urllib.request import build_opener, ProxyHandler
from http.server import ThreadingHTTPServer

from test_api_operacao import operacao, criar_cenario, carregar, obter, post


def medir(cliente, fonte, temperatura=0, umidade=0, atraso=1, entrada=1):
    return post(cliente, f"sensores/{fonte}/leituras", {
        "entryId": entrada,
        "measuredAt": (datetime.now(timezone.utc) - timedelta(seconds=atraso)).isoformat(),
        "temperature": temperatura, "humidity": umidade,
    })


def test_publico_mostra_medicao_valida_inclusive_zero_sem_expor_dados_internos(operacao):
    (lote,), _, fonte, _, _ = criar_cenario(operacao)
    medir(operacao, fonte)
    publico = obter(operacao, f"publico/{lote['publicCode']}")
    assert publico['temperature'] == 0
    assert publico['humidity'] == 0
    assert publico['latestAt']
    assert publico['monitoring']['state'] == 'atualizado'
    assert publico['seal']['elegivel'] is False
    assert not {'client','destination','sensor','environmentId','trip','events','token'} & publico.keys()
    assert publico['readings'][0]['temperatura_c'] == 0
    assert not {'fonte_id','fonte','ambiente','responsavel'} & publico['readings'][0].keys()
    assert not {'sensorName','environmentName','sourceLatestAt'} & publico['monitoring'].keys()


def test_medicao_antiga_tem_estado_explicito_sem_perder_historico(operacao):
    (lote,), _, fonte, _, _ = criar_cenario(operacao)
    medir(operacao, fonte, temperatura=8, atraso=360)
    publico = obter(operacao, f"publico/{lote['publicCode']}")
    assert publico['temperature'] == 8
    assert publico['monitoring']['state'] == 'desatualizado'
    assert publico['monitoring']['ageSeconds'] >= 360
    assert publico['seal']['elegivel'] is False


def test_compartimento_sem_sensor_nao_toma_leituras_da_camara(operacao):
    (lote,), viagem, fonte, compartimento, _ = criar_cenario(operacao)
    lote = carregar(operacao, lote, viagem, compartimento,
                    (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat())
    medir(operacao, fonte, temperatura=24)
    atual = obter(operacao, f"lotes/{lote['id']}")
    publico = obter(operacao, f"publico/{lote['publicCode']}")
    assert atual['temperature'] is None
    assert atual['monitoring']['state'] == 'sem_sensor'
    assert publico['temperature'] is None
    assert publico['latestAt'] is None
    assert publico['monitoring']['state'] == 'sem_sensor'


def test_transferencia_sensor_so_associa_medicoes_do_periodo_correto(operacao):
    (lote,), viagem, fonte, compartimento, _ = criar_cenario(operacao)
    lote = carregar(operacao, lote, viagem, compartimento,
                    (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat())
    medir(operacao, fonte, temperatura=25, atraso=80)
    post(operacao, f"sensores/{fonte}/vincular", {
        'environmentId': compartimento,
        'effectiveAt': (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(),
    })
    medir(operacao, fonte, temperatura=3, atraso=20, entrada=2)
    resultado = obter(operacao, f"lotes/{lote['id']}/leituras")
    assert resultado['total'] == 1
    assert resultado['items'][0]['temperatura_c'] == 3
    publico = obter(operacao, f"publico/{lote['publicCode']}")
    assert publico['temperature'] == 3
    assert publico['monitoring']['state'] == 'atualizado'


def test_qr_proxy_repassa_resumo_com_medicao_e_bloqueia_campos_privados(monkeypatch):
    caminho = Path(__file__).resolve().parents[2] / 'tools/servir_qr_local.py'
    spec = importlib.util.spec_from_file_location('proxy_resumo_teste', caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    documento = {'id':'PS-1','fruit':'Uva','producer':'Produtor','origin':'Origem',
                 'seal':{'elegivel':False},'temperature':3,'humidity':90,'latestAt':'2026-11-24T23:45:00Z',
                 'range':[0,2],'phase':1,'monitoring':{'state':'atualizado','message':'Medição recebida','ageSeconds':1,
                 'environmentName':'Câmara interna','sensorName':'Sensor interno','sourceLatestAt':'interno'},
                 'client':'Não divulgar','token':'segredo-ficticio','readings':[1,2]}
    monkeypatch.setattr(modulo.cliente, 'open', lambda *args, **kwargs: io.BytesIO(json.dumps(documento).encode()))
    servidor = ThreadingHTTPServer(('127.0.0.1',0), modulo.PaginaPublica)
    servidor.subrede = IPv4Network('127.0.0.0/8')
    thread = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{servidor.server_port}/api/v1/publico/codigo123', timeout=5) as resposta:
            publico = json.load(resposta)
        assert publico['temperature'] == 3
        assert publico['latestAt']
        assert publico['range'] == [0,2]
        assert publico['phase'] == 1
        assert publico['monitoring'] == {'state':'atualizado','message':'Medição recebida','ageSeconds':1}
        assert not {'client','token'} & publico.keys()
        assert publico['readings'] == []
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=5)
