"""Proxy público preserva paginação e nunca libera um trajeto estático."""

import importlib.util
from ipaddress import IPv4Network
import io
import json
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler

import pytest


@pytest.fixture
def proxy_publico(monkeypatch):
    caminho = Path(__file__).resolve().parents[2] / 'tools/servir_qr_local.py'
    spec = importlib.util.spec_from_file_location('proxy_qr_completo_teste', caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    documento = {'id': 'PS-QR', 'fruit': 'Uva', 'producer': 'Produtor', 'origin': 'Origem',
                 'seal': {'elegivel': False}, 'range': [0, 2], 'readingCount': 501, 'readingOffset': 100,
                 'readingLimit': 100, 'readings': [{'temperatura_c': 3, 'fonte_id': 66, 'responsavel': 'Privado'}],
                 'analysis': {'amostras': 501, 'lacunas': [{'inicio': '2026-01-01', 'responsavel': 'Privado'}]*500,
                              'detailCounts': {'lacunas': 501}},
                 'route': {'available': False, 'total': 99, 'items': [{'latitude': 10, 'longitude': 20}]},
                 'client': 'Privado', 'token': 'nao-publicar'}
    chamadas = []
    def api(url, **kwargs):
        chamadas.append(url)
        return io.BytesIO(json.dumps(documento).encode())
    monkeypatch.setattr(modulo.cliente, 'open', api)
    servidor = ThreadingHTTPServer(('127.0.0.1', 0), modulo.PaginaPublica)
    servidor.subrede = IPv4Network('127.0.0.0/8')
    thread = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    origem = f'http://127.0.0.1:{servidor.server_port}'
    cliente = build_opener(ProxyHandler({}))
    try:
        yield modulo, documento, chamadas, cliente, origem
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=5)


def test_proxy_repassa_paginas_e_projeta_campos_aninhados(proxy_publico):
    _, _, chamadas, cliente, origem = proxy_publico
    with cliente.open(origem+'/api/v1/publico/codigo123?offset=100&limit=100&route_offset=2&route_limit=5') as resposta:
        dados = json.load(resposta)
        assert resposta.headers['Cache-Control'] == 'no-store'
        assert resposta.headers['Referrer-Policy'] == 'no-referrer'
    assert chamadas[0].endswith('?offset=100&limit=100&route_offset=2&route_limit=5')
    assert dados['readingCount'] == 501 and dados['readingOffset'] == 100
    assert dados['readings'] == [{'temperatura_c': 3}]
    assert dados['analysis']['detailCounts']['lacunas'] == 501
    assert all('responsavel' not in item for item in dados['analysis']['lacunas'])
    assert dados['route']['items'] == [] and dados['route']['total'] == 0
    assert not {'client', 'token'} & dados.keys()


def test_proxy_rota_liberada_omite_identificadores_da_fonte(proxy_publico):
    _, documento, _, cliente, origem = proxy_publico
    documento['route'] = {'available': True, 'total': 1, 'offset': 0, 'limit': 500,
                         'items': [{'latitude': 10, 'longitude': 20, 'measuredAt': '2026-01-01',
                                    'sourceId': 99, 'entryId': 'segredo', 'token': 'privado'}]}
    with cliente.open(origem+'/api/v1/publico/codigo123') as resposta:
        dados = json.load(resposta)
    assert dados['route']['items'] == [{'latitude': 10, 'longitude': 20, 'measuredAt': '2026-01-01'}]


@pytest.mark.parametrize('consulta', ['offset=-1', 'limit=501', 'offset=1&offset=2', 'sensorId=1',
                                      'offset=999999999999999999999999', 'route_limit=0'])
def test_proxy_recusa_consulta_invalida_sem_chamar_api(proxy_publico, consulta):
    _, _, chamadas, cliente, origem = proxy_publico
    with pytest.raises(HTTPError) as erro:
        cliente.open(origem+'/api/v1/publico/codigo123?'+consulta)
    assert erro.value.code == 422 and chamadas == []


def test_proxy_bloqueia_trajeto_mesmo_quando_arquivo_existe(proxy_publico, monkeypatch, tmp_path):
    modulo, _, chamadas, cliente, origem = proxy_publico
    diretorio = tmp_path/'mapas/publicos'
    diretorio.mkdir(parents=True)
    (diretorio/'codigo12.json').write_text('{"latitude":10}')
    monkeypatch.setattr(modulo, 'FRONT', tmp_path)
    monkeypatch.setattr(modulo, 'ARQUIVOS_DE_TRAJETO', diretorio, raising=False)
    with pytest.raises(HTTPError) as erro:
        cliente.open(origem+'/mapas/publicos/codigo12.json')
    assert erro.value.code == 404 and chamadas == []
    with pytest.raises(HTTPError) as erro:
        cliente.open(origem+'/api/v1/contexto')
    assert erro.value.code == 404 and chamadas == []


def test_proxy_entrega_ativos_e_politica_para_grafico_e_mapa(proxy_publico):
    _, _, _, cliente, origem = proxy_publico
    for caminho in ['/publico-lote.html', '/js/publico-paginacao.js', '/vendor/chart.umd.js',
                    '/vendor/leaflet/leaflet.js', '/vendor/leaflet/leaflet.css']:
        with cliente.open(origem+caminho) as resposta:
            assert resposta.status == 200
            assert 'https://tile.openstreetmap.org' in resposta.headers['Content-Security-Policy']
