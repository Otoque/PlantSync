"""Conservação pública sem dados internos e rota liberada somente ao concluir."""

from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import select

from models.operacao import FontePosicao, LeituraFonte, LoteOperacional, PosicaoViagem, Viagem
from test_api_operacao import carregar, criar_cenario, headers, obter, operacao, post, utc_depois


def publico(cliente, lote, consulta=""):
    resposta = cliente.get(f"publico/{lote['publicCode']}{consulta}")
    assert resposta.status_code == 200, resposta.text
    return resposta.json()


def pontos(banco, passado, segundos):
    inicio = datetime.fromisoformat(passado).replace(tzinfo=None)
    with banco() as sessao:
        viagem = sessao.scalar(select(Viagem).where(Viagem.codigo == "V-1"))
        fonte = FontePosicao(viagem_id=viagem.id, fonte="externa", ator="conta:1",
                             autor_nome="Responsável privado QA", inicio=inicio)
        sessao.add(fonte)
        sessao.flush()
        for indice, segundo in enumerate(segundos):
            sessao.add(PosicaoViagem(viagem_id=viagem.id, fonte_id=fonte.id, fonte="externa",
                        entrada=f"gps-{indice}", latitude=-9.4 + indice / 1000, longitude=-40.5,
                        precisao=10, medida_em=inicio + timedelta(seconds=segundo), recebida_em=inicio))
        sessao.commit()


def movimentar(cliente, lote, acao, passado, segundos):
    atual = obter(cliente, f"lotes/{lote['id']}")
    return post(cliente, f"lotes/{lote['id']}/{acao}", {
        "version": atual["version"], "effectiveAt": utc_depois(passado, segundos),
    })


def sem_dados_internos(valor):
    proibidos = {"client", "cliente", "destination", "destinationType", "responsavel", "responsible",
                 "responsibleCompanyId", "sourceId", "fonte_id", "fonte", "ambiente", "environmentId",
                 "token", "entryId", "entry_id", "receivedAt", "recebida_em", "events", "vehicle",
                 "carrier", "plannedRoute", "tripId", "empresa_id", "autor", "author"}
    if isinstance(valor, dict):
        assert not proibidos.intersection(valor), valor
        for item in valor.values():
            sem_dados_internos(item)
    elif isinstance(valor, list):
        for item in valor:
            sem_dados_internos(item)


def test_qr_sem_login_mostra_conservacao_com_projecao_aninhada(operacao):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    post(operacao, f"sensores/{fonte}/leituras", {"entryId": 1, "measuredAt": utc_depois(passado, 45),
                                               "temperature": 0, "humidity": 0})
    dados = publico(operacao, lote)
    assert dados["temperature"] == dados["humidity"] == 0
    assert dados["readingCount"] == dados["analysis"]["amostras"] == 1
    assert dados["readings"][0]["temperatura_c"] == 0
    assert dados["readings"][0]["quebra"] is True
    assert dados["seal"]["elegivel"] is False
    sem_dados_internos(dados)
    assert "Sensor A" not in json.dumps(dados, ensure_ascii=False)
    assert dados["route"]["available"] is False


def test_rota_concluida_recorta_cada_lote_e_reabertura_bloqueia(operacao, banco):
    (primeiro, segundo), viagem, _, ambiente, passado = criar_cenario(operacao, segundo=True)
    primeiro = carregar(operacao, primeiro, viagem, ambiente, utc_depois(passado, 60))
    segundo = carregar(operacao, segundo, viagem, ambiente, utc_depois(passado, 70))
    movimentar(operacao, primeiro, "despachar", passado, 80)
    movimentar(operacao, segundo, "despachar", passado, 90)
    pontos(banco, passado, [20, 60, 80, 90, 199, 200, 239, 240])
    movimentar(operacao, primeiro, "receber", passado, 200)
    pendente = publico(operacao, primeiro)
    assert pendente["route"]["available"] is False
    assert "latitude" not in json.dumps(pendente)
    movimentar(operacao, segundo, "receber", passado, 240)
    dados = publico(operacao, primeiro, "?route_limit=2")
    assert dados["route"]["available"] is True
    assert dados["route"]["total"] == 3
    assert [p["measuredAt"] for p in dados["route"]["items"]] == [utc_depois(passado, s).replace("+00:00", "Z") for s in [80, 90]]
    assert dados["route"]["items"][0]["break"] is True
    proxima = publico(operacao, primeiro, "?route_offset=2&route_limit=2")
    assert len(proxima["route"]["items"]) == 1
    sem_dados_internos(dados)
    outra_rota = publico(operacao, segundo)["route"]
    assert outra_rota["total"] == 4
    assert outra_rota["items"][0]["measuredAt"] == utc_depois(passado, 90).replace("+00:00", "Z")
    atual = obter(operacao, f"lotes/{segundo['id']}")
    post(operacao, f"lotes/{segundo['id']}/retornar", {"version": atual["version"], "reason": "Corrigir recebimento"})
    resposta = operacao.get(f"publico/{primeiro['publicCode']}")
    assert resposta.json()["route"]["available"] is False
    assert "latitude" not in resposta.text
    assert resposta.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("retirado", ["arquivado", "retornado"])
def test_participante_historico_nao_recebido_impede_publicar_rota(operacao, banco, retirado):
    (primeiro, segundo), viagem, _, ambiente, passado = criar_cenario(operacao, segundo=True)
    carregar(operacao, primeiro, viagem, ambiente, utc_depois(passado, 60))
    carregar(operacao, segundo, viagem, ambiente, utc_depois(passado, 70))
    movimentar(operacao, primeiro, "despachar", passado, 80)
    movimentar(operacao, primeiro, "receber", passado, 200)
    pontos(banco, passado, [90, 100])
    atual = obter(operacao, f"lotes/{segundo['id']}")
    if retirado == "arquivado":
        post(operacao, f"lotes/{segundo['id']}/arquivar", {"version": atual["version"], "reason": "Retirar cadastro"})
    else:
        post(operacao, f"lotes/{segundo['id']}/retornar", {"version": atual["version"],
             "environmentId": segundo["environmentId"], "reason": "Retornar à preparação"})
    dados = publico(operacao, primeiro)
    assert dados["route"]["available"] is False
    assert "latitude" not in json.dumps(dados)


def test_recebimento_futuro_nao_libera_rota(operacao, banco):
    (lote,), viagem, _, ambiente, passado = criar_cenario(operacao)
    carregar(operacao, lote, viagem, ambiente, utc_depois(passado, 60))
    movimentar(operacao, lote, "despachar", passado, 80)
    post(operacao, f"lotes/{lote['id']}/receber", {
        "effectiveAt": (datetime.now(timezone.utc) + timedelta(minutes=4)).isoformat(),
    })
    pontos(banco, passado, [90])
    assert publico(operacao, lote)["route"]["available"] is False


def test_rota_publica_marca_troca_de_fonte_e_lacuna_sem_expor_identidades(operacao, banco):
    (lote,), viagem, _, ambiente, passado = criar_cenario(operacao)
    carregar(operacao, lote, viagem, ambiente, utc_depois(passado, 60))
    movimentar(operacao, lote, "despachar", passado, 80)
    movimentar(operacao, lote, "receber", passado, 1190)
    pontos(banco, passado, [90, 95])
    pontos(banco, passado, [100, 105, 1100])
    with banco() as sessao:
        fontes = list(sessao.scalars(select(FontePosicao).order_by(FontePosicao.id)))
        troca = datetime.fromisoformat(utc_depois(passado, 100)).replace(tzinfo=None)
        fontes[0].fim = troca
        fontes[1].inicio = troca
        sessao.commit()
    dados = publico(operacao, lote)
    assert [p['break'] for p in dados['route']['items']] == [True, False, True, False, True]
    sem_dados_internos(dados)


def test_paginas_publicas_declaram_total_e_analise_completa(operacao, banco):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    inicio = datetime.fromisoformat(passado).replace(tzinfo=None)
    with banco() as sessao:
        sessao.add_all([LeituraFonte(fonte_id=fonte, entry_id=i+1, data_hora=inicio + timedelta(seconds=40+i),
                        recebida_em=inicio, temperatura_c=i % 20, umidade_pct=70) for i in range(501)])
        sessao.commit()
    primeira = publico(operacao, lote, "?limit=2")
    segunda = publico(operacao, lote, "?offset=2&limit=2")
    assert primeira["readingCount"] == primeira["analysis"]["amostras"] == 501
    assert len(primeira["readings"]) == 2
    assert segunda["readingOffset"] == 2 and segunda["readingLimit"] == 2
    assert primeira["readings"][1]["data_hora"] < segunda["readings"][0]["data_hora"]
    assert len(publico(operacao, lote)["readings"]) == 500
    for consulta in ["?offset=-1", "?limit=0", "?limit=501", "?route_offset=-1", "?route_limit=501", "?offset=99999999999999999999"]:
        assert operacao.get(f"publico/{lote['publicCode']}{consulta}").status_code == 422


def test_projecao_rejeita_estruturas_privadas_e_informa_recorte_analitico():
    from services.conservacao_publica import analise_publica, campos_publicos, leitura_publica
    assert campos_publicos({"a": {"token": "privado"}}, ["a", "ausente"]) == {}
    assert leitura_publica({"temperatura_c": 0, "responsavel": "Privado"}) == {"temperatura_c": 0}
    dados = analise_publica({"amostras": 1, "nivel": {"token": "Privado"},
             "etapas": [{"fase": 1, "responsavel": "Privado", "amostras": 1}],
             "lacunas": [{"inicio": "2026-01-01", "responsavel": "Privado"}] * 501})
    assert "nivel" not in dados
    assert len(dados["lacunas"]) == 500 and dados["detailCounts"]["lacunas"] == 501
    assert analise_publica(dados) == dados
    sem_dados_internos(dados)


def test_laudo_privado_nao_depende_do_documento_publico(operacao, monkeypatch):
    from services import operacao_monitoramento
    (lote,), _, _, _, _ = criar_cenario(operacao)
    def publico_indisponivel(*args, **kwargs):
        raise AssertionError("Laudo privado não deve montar a rota pública")
    monkeypatch.setattr(operacao_monitoramento, "resumo_publico", publico_indisponivel)
    dados = obter(operacao, f"lotes/{lote['id']}/laudo")
    assert "events" in dados and "route" not in dados


def test_codigo_arquivado_ou_inexistente_nao_abre_laudo_publico(operacao):
    (lote,), _, _, _, _ = criar_cenario(operacao)
    post(operacao, f"lotes/{lote['id']}/arquivar", {"version": lote["version"], "reason": "Retirar teste"})
    assert operacao.get(f"publico/{lote['publicCode']}").status_code == 404
    assert operacao.get("publico/codigo-inexistente").status_code == 404


@pytest.mark.parametrize("caminho", ["/mapas/publicos/abcdefgh.json", "/MAPAS/PUBLICOS/abcdefgh.json", "/mapas%5Cpublicos%5Cabcdefgh.json"])
def test_trajeto_estatico_nao_contorna_politica_de_publicacao(cliente_sem_login, caminho):
    resposta = cliente_sem_login.get(caminho)
    assert resposta.status_code == 404
    assert resposta.headers["Cache-Control"] == "no-store"
    assert "Consulte a rota" in resposta.text


def test_trajeto_estatico_bloqueado_com_aplicacao_em_subpasta(cliente_sem_login):
    from fastapi.testclient import TestClient
    from app import app
    cliente = TestClient(app, root_path='/plantsync')
    resposta = cliente.get('/plantsync/mapas/publicos/abcdefgh.json')
    assert resposta.status_code == 404
    assert resposta.headers.get('Cache-Control') == 'no-store'
    assert 'Consulte a rota' in resposta.text
