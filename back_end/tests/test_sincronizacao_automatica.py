"""Importação autônoma com sessões descartáveis e transporte controlado."""
from datetime import datetime, timedelta
from threading import Event, Thread
from time import monotonic

import pytest
from sqlalchemy import func, select

from models.contas import Empresa
from models.operacao import ArquivoCadastro, FonteSensor, LeituraFonte
from services import thingspeak
from services.datas import agora_utc
from services.erros import ErroThingSpeak
from services.sincronizacao_automatica import SincronizadorAutomatico, intervalo_configurado
from test_api_operacao import criar_cenario, obter, operacao
from test_api_operacao import headers


def leitura(numero=1, data=None):
    return dict(entry_id=numero, data_hora=data or agora_utc()-timedelta(seconds=5),
                temperatura_c=12, umidade_pct=70, luminosidade_lux=20)


def cadastrar(banco):
    with banco() as s:
        s.add_all([Empresa(id=1, nome='Ativa'), Empresa(id=2, nome='Inativa', ativo=False)])
        s.flush()
        for id, empresa, canal in [(1,1,11),(2,1,22),(3,2,33),(4,1,None),(5,1,55)]:
            s.add(FonteSensor(id=id, empresa_id=empresa, nome=f'Sensor {id}', tipo='thingspeak', canal=canal))
        s.add(ArquivoCadastro(tipo='sensor', recurso_id='5', empresa_id=1,
                             documento={}, arquivado_em=agora_utc()))
        s.commit()


def test_filtra_fontes_isola_falha_e_deduplica(banco, caplog):
    cadastrar(banco)
    chamadas=[]
    def transporte(canal, **kwargs):
        chamadas.append(canal)
        if canal==11:
            raise ErroThingSpeak('segredo-nao-pode-vazar')
        return [leitura(),leitura()]
    worker=SincronizadorAutomatico(banco, intervalo=60, transporte=transporte)
    worker.ciclo();worker.ciclo()
    assert chamadas==[11,22,11,22]
    with banco() as s:
        assert s.scalar(select(func.count()).select_from(LeituraFonte))==1
        assert s.scalar(select(LeituraFonte.fonte_id))==2
    assert 'segredo-nao-pode-vazar' not in caplog.text


@pytest.mark.parametrize('alteracao',['arquivo','empresa','canal'])
def test_revalida_depois_da_rede(banco, alteracao):
    cadastrar(banco)
    def transporte(canal, **kwargs):
        with banco() as s:
            if alteracao=='arquivo':
                s.add(ArquivoCadastro(tipo='sensor', recurso_id='1', empresa_id=1,
                                     documento={}, arquivado_em=agora_utc()))
            elif alteracao=='empresa':s.get(Empresa,1).ativo=False
            else:s.get(FonteSensor,1).canal=99
            s.commit()
        return [leitura()]
    worker=SincronizadorAutomatico(banco, intervalo=60, transporte=transporte)
    # Somente a fonte 1 é alvo deste ensaio.
    from services.operacao_monitoramento import sincronizar_fonte
    with banco() as s:
        assert sincronizar_fonte(s,1,transporte=transporte) is None
        assert s.scalar(select(func.count()).select_from(LeituraFonte))==0


def test_desativado_nao_abre_sessao():
    def proibida():raise AssertionError('Não abrir banco desativado')
    worker=SincronizadorAutomatico(proibida,intervalo=0)
    worker.iniciar();worker.ciclo();worker.parar()
    assert worker.thread is None


def test_parada_espera_pedido_em_curso_sem_orfao(banco):
    cadastrar(banco)
    entrou,liberar=Event(),Event()
    chamadas=[]
    def transporte(canal, **kwargs):
        chamadas.append(canal);entrou.set()
        assert liberar.wait(3)
        return [leitura()]
    worker=SincronizadorAutomatico(banco,intervalo=.01,transporte=transporte)
    worker.iniciar()
    assert entrou.wait(3)
    encerramento=Thread(target=worker.parar);encerramento.start()
    assert worker.parada.wait(3)
    liberar.set();encerramento.join(3)
    assert not encerramento.is_alive() and not worker.thread.is_alive()
    assert chamadas==[11]
    with banco() as s:
        assert s.scalar(select(func.count()).select_from(LeituraFonte))==0


def test_paginacao_interrompe_antes_da_proxima_chamada(monkeypatch):
    evento=Event();chamadas=[]
    def pagina(canal,parametros):
        chamadas.append(canal);evento.set()
        return [leitura()]*thingspeak.LIMITE_POR_CONSULTA
    monkeypatch.setattr(thingspeak,'buscar_pagina',pagina)
    with pytest.raises(thingspeak.SincronizacaoCancelada):
        thingspeak.buscar_leituras(11,cancelado=evento.is_set)
    assert chamadas==[11]


def test_servidor_importa_sem_login_e_preserva_permanencia(operacao,banco,monkeypatch):
    lotes,_,sensor,_,passado=criar_cenario(operacao)
    with banco() as s:
        fonte=s.get(FonteSensor,sensor);fonte.tipo='thingspeak';fonte.canal=11;s.commit()
    preparado=datetime.fromisoformat(lotes[0]['preparedAt']).replace(tzinfo=None)
    entradas=[leitura(1,preparado-timedelta(seconds=1)),leitura(2,preparado+timedelta(seconds=1))]
    recebeu=Event()
    from services import operacao_monitoramento
    confirmar=operacao_monitoramento.confirmar
    def apos_commit(sessao):
        confirmar(sessao);recebeu.set()
    monkeypatch.setattr(operacao_monitoramento,'confirmar',apos_commit)
    def transporte(canal,**kwargs):return entradas
    worker=SincronizadorAutomatico(banco,intervalo=60,transporte=transporte)
    worker.iniciar();assert recebeu.wait(3)
    worker.parar()
    dados=obter(operacao,f"lotes/{lotes[0]['id']}/leituras")
    assert [item['entry_id'] for item in dados['items']]==[2]
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==2
    ultimo=obter(operacao,f"lotes/{lotes[0]['id']}")['latestAt']
    worker=SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[])
    worker.ciclo()
    assert obter(operacao,f"lotes/{lotes[0]['id']}")['latestAt']==ultimo


@pytest.mark.parametrize('valor,esperado',[('0',0),('15',15),('3600',3600),('1',60),('14.9',60),('3601',60),('1e100',60),('60',60),('-1',60),('nan',60),('inf',60),('erro',60)])
def test_intervalo(monkeypatch,valor,esperado):
    monkeypatch.setenv('PLANTSYNC_THINGSPEAK_SYNC_INTERVALO',valor)
    assert intervalo_configurado()==esperado


def test_ciclos_nao_sobrepoem_e_esperam_intervalo_apos_fim(banco):
    cadastrar(banco)
    with banco() as s:
        s.get(FonteSensor,2).canal=None;s.commit()
    iniciou=[];terminou=[];segundo=Event()
    def transporte(canal,**kwargs):
        iniciou.append(monotonic())
        if len(iniciou)==2:segundo.set()
        Event().wait(.03)
        terminou.append(monotonic())
        return []
    worker=SincronizadorAutomatico(banco,intervalo=.08,transporte=transporte)
    worker.iniciar();worker.iniciar()
    assert segundo.wait(3)
    worker.parar()
    assert len(iniciou)==2 and iniciou[1]-terminou[0]>=.07


def test_lifespan_inicia_e_encerra_importador(monkeypatch,banco):
    import asyncio
    import app as modulo
    eventos=[]
    class Worker:
        def __init__(self,fabrica):assert fabrica is banco
        def iniciar(self):eventos.append('iniciou')
        def parar(self):eventos.append('parou')
    monkeypatch.setattr(modulo,'engine',banco.kw['bind'])
    monkeypatch.setattr(modulo,'SessaoLocal',banco)
    monkeypatch.setattr(modulo,'SincronizadorAutomatico',Worker)
    monkeypatch.setattr(modulo,'PLANTSYNC_USUARIO','')
    monkeypatch.setattr(modulo,'PLANTSYNC_SENHA','')
    async def executar():
        async with modulo.ao_iniciar(modulo.app):assert eventos==['iniciou']
    asyncio.run(executar())
    assert eventos==['iniciou','parou']


def test_analisa_uma_vez_apos_todas_as_fontes(banco,monkeypatch):
    from services import operacao_monitoramento as monitoramento
    cadastrar(banco)
    chamadas=[]
    def analisar(s,empresa_id):
        chamadas.append((empresa_id,s.scalar(select(func.count()).select_from(LeituraFonte))))
    monkeypatch.setattr(monitoramento,'gerar_ocorrencias',analisar)
    worker=SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[leitura()])
    worker.ciclo()
    assert chamadas==[(1,2)]


def test_falha_de_analise_nao_desfaz_medicoes(banco,monkeypatch):
    from services import operacao_monitoramento as monitoramento
    cadastrar(banco)
    def falhar(*args):raise ValueError('Falha controlada')
    monkeypatch.setattr(monitoramento,'gerar_ocorrencias',falhar)
    SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[leitura()]).ciclo()
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==2


def test_amostra_nao_invalida_formulario_de_cadastro(operacao,banco):
    from services.operacao_monitoramento import sincronizar_fonte
    _,_,sensor,_,_=criar_cenario(operacao)
    with banco() as s:
        fonte=s.get(FonteSensor,sensor);fonte.tipo='thingspeak';fonte.canal=11;s.commit()
    versao=next(item['version'] for item in obter(operacao,'sensores') if item['id']==sensor)
    with banco() as s:sincronizar_fonte(s,sensor,transporte=lambda *a,**k:[leitura()])
    resposta=operacao.patch(f'sensores/{sensor}',headers=headers(),json={
        'version':versao,'reason':'Correção após telemetria','name':'Nome corrigido'})
    assert resposta.status_code==200,resposta.text


def test_cancelamento_antes_do_commit_reverte_amostra(banco,monkeypatch):
    from services import operacao_monitoramento as monitoramento
    cadastrar(banco);parada=Event();original=monitoramento.ingerir_leitura
    def ingerir(*args):
        resultado=original(*args);parada.set();return resultado
    monkeypatch.setattr(monitoramento,'ingerir_leitura',ingerir)
    with banco() as s:
        with pytest.raises(thingspeak.SincronizacaoCancelada):
            monitoramento.sincronizar_fonte(s,1,cancelado=parada.is_set,transporte=lambda *a,**k:[leitura()])
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==0


def test_parada_na_analise_nao_inicia_proxima_empresa(banco,monkeypatch):
    from services import operacao_monitoramento as monitoramento
    cadastrar(banco)
    with banco() as s:s.get(Empresa,2).ativo=True;s.commit()
    worker=SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[leitura()])
    chamadas=[]
    def analisar(s,empresa_id):
        chamadas.append(empresa_id);worker.parada.set()
    monkeypatch.setattr(monitoramento,'gerar_ocorrencias',analisar)
    worker.ciclo()
    assert chamadas==[1]
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==3


def test_manual_analisa_uma_vez_e_falha_nao_perde_amostras(operacao,banco,monkeypatch):
    from services import operacao_monitoramento as monitoramento
    _,_,sensor,_,_=criar_cenario(operacao)
    with banco() as s:
        fonte=s.get(FonteSensor,sensor);fonte.tipo='thingspeak';fonte.canal=11
        s.add(FonteSensor(empresa_id=1,nome='Outra fonte',tipo='thingspeak',canal=22));s.commit()
    monkeypatch.setattr(thingspeak,'buscar_leituras',lambda *a,**k:[leitura()])
    chamadas=[]
    def analisar(s,empresa_id):
        chamadas.append(s.scalar(select(func.count()).select_from(LeituraFonte)))
        raise ValueError('Erro controlado na análise')
    monkeypatch.setattr(monitoramento,'gerar_ocorrencias',analisar)
    resposta=operacao.post('sincronizar',headers=headers(),json={})
    assert resposta.status_code==200,resposta.text
    assert chamadas==[2] and resposta.json()['novas']==2 and resposta.json()['falhas']
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==2


def test_falha_de_analise_de_empresa_nao_interrompe_seguinte(banco,monkeypatch,caplog):
    from services import sincronizacao_automatica as automatico
    cadastrar(banco)
    with banco() as s:s.get(Empresa,2).ativo=True;s.commit()
    chamadas=[]
    def analisar(s,empresa_id,**kwargs):
        chamadas.append(empresa_id)
        if empresa_id==1:raise RuntimeError('segredo-do-ensaio')
        return True
    monkeypatch.setattr(automatico,'analisar_empresa',analisar)
    SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[leitura()]).ciclo()
    assert chamadas==[1,2] and 'segredo-do-ensaio' not in caplog.text
    with banco() as s:assert s.scalar(select(func.count()).select_from(LeituraFonte))==3


def test_importar_fonte_a_nao_gera_ausencia_falsa_para_lote_b(operacao,banco,monkeypatch):
    from test_api_operacao import post, utc_depois
    from services import operacao_monitoramento as monitoramento
    from models.operacao import Ocorrencia
    lotes,_,sensor_a,_,passado=criar_cenario(operacao)
    ambiente_b=post(operacao,'ambientes',{'name':'Câmara B','type':'camara'},codigo=201)['id']
    sensor_b=post(operacao,'sensores',{'name':'Fonte B','type':'thingspeak','channel':22,
                                    'environmentId':ambiente_b,'effectiveAt':passado},codigo=201)['id']
    post(operacao,'lotes',{'id':'PS-B','fruitId':lotes[0]['fruitId'],'client':'QA','destination':'QA',
                         'environmentId':ambiente_b,'preparedAt':utc_depois(passado,30)},codigo=201)
    with banco() as s:
        fonte=s.get(FonteSensor,sensor_a);fonte.tipo='thingspeak';fonte.canal=11;s.commit()
    monkeypatch.setattr(monitoramento,'obter_fluxo',lambda *a,**k:{'absenceMinutes':5})
    SincronizadorAutomatico(banco,intervalo=60,transporte=lambda *a,**k:[leitura()]).ciclo()
    with banco() as s:
        assert s.scalar(select(func.count()).select_from(LeituraFonte))==2
        assert s.scalar(select(func.count()).select_from(Ocorrencia).where(Ocorrencia.tipo=='ausencia'))==0
