"""Ciclo V6: totais completos, dia do perfil e filtros autorizados."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from models.contas import Conta, PermissoesPapel, VinculoConta
from models.operacao import ArquivoCadastro, CompartilhamentoLote, LoteOperacional
from models.preferencias import PreferenciaConta
from services import painel
from test_api_operacao import compartilhar, criar_cenario, headers, obter, operacao, post, utc_depois


def duplicar_lote(sessao, modelo, numero, **alteracoes):
    dados = {coluna.name: getattr(modelo, coluna.name) for coluna in LoteOperacional.__table__.columns
             if coluna.name not in {"id", "codigo", "codigo_publico"}}
    dados.update(alteracoes)
    lote = LoteOperacional(codigo=f"PS-{numero:04}", codigo_publico=f"publico-v6-{numero}", **dados)
    sessao.add(lote)
    sessao.flush()
    return lote


def test_ciclo_151_lotes_arquivo_e_empresas(operacao, banco):
    criar_cenario(operacao)
    with banco() as sessao:
        modelo = sessao.scalar(select(LoteOperacional))
        for numero in range(2, 152):
            duplicar_lote(sessao, modelo, numero, fase=(numero - 1) % 3)
        arquivado = duplicar_lote(sessao, modelo, 152)
        sessao.add(ArquivoCadastro(empresa_id=1, tipo="lote", recurso_id=str(arquivado.id), documento={},
                                  arquivado_em=datetime.now(timezone.utc).replace(tzinfo=None),
                                  ))
        duplicar_lote(sessao, modelo, 153, empresa_id=3)
        sessao.commit()
    resposta = operacao.get("painel/resumo", headers=headers())
    assert resposta.status_code == 200, resposta.text
    assert resposta.headers["Cache-Control"] == "no-store"
    resumo = resposta.json()
    assert resumo["phases"] == {"preparacao": 51, "despacho": 50, "transito": 50, "recebido": 0}
    assert resumo["activeTotal"] == resumo["cycleTotal"] == 151
    assert obter(operacao, "painel/resumo", empresa=3)["cycleTotal"] == 1
    assert len(obter(operacao, "lotes?fase=2&limit=2&offset=48")) == 2


def test_dia_do_perfil_fronteiras_e_retorno(operacao, banco, monkeypatch):
    criar_cenario(operacao)
    agora = datetime(2026, 12, 1, 15)
    monkeypatch.setattr(painel, "agora_utc", lambda: agora)
    with banco() as sessao:
        sessao.add(PreferenciaConta(conta_id=1, nome="Perfil", fuso="Asia/Tokyo"))
        lote = sessao.scalar(select(LoteOperacional))
        lote.fase, lote.recebido_em = 3, datetime(2026, 12, 1, 15)  # início do dia 2 no perfil
        duplicar_lote(sessao, lote, 2, recebido_em=datetime(2026, 12, 2, 15))  # fim excluído
        duplicar_lote(sessao, lote, 3, recebido_em=datetime(2026, 12, 1, 14, 59, 59))
        duplicar_lote(sessao, lote, 4, fase=2)  # retorno, timestamp antigo não torna recebido
        sessao.commit()
    resumo = obter(operacao, "painel/resumo")
    assert resumo["period"] == {"timeZone": "Asia/Tokyo", "receivedFrom": "2026-12-01T15:00:00Z",
                                "receivedUntil": "2026-12-02T15:00:00Z"}
    assert resumo["phases"]["recebido"] == 1
    assert resumo["activeTotal"] == 1 and resumo["cycleTotal"] == 2
    assert [l["id"] for l in obter(operacao, "lotes") if l["phase"] == 3] == ["PS-0003", "PS-0002", "PS-0001"]
    resposta = operacao.get("lotes", params={"fase": 3, "recebido_desde": resumo["period"]["receivedFrom"],
                                            "recebido_ate": resumo["period"]["receivedUntil"]}, headers=headers())
    assert resposta.status_code == 200, resposta.text
    assert [l["id"] for l in resposta.json()] == ["PS-0001"]


@pytest.mark.parametrize("parametros", [
    {"recebido_desde": "2026-12-01T03:00:00Z"},
    {"fase": 2, "recebido_desde": "2026-12-01T03:00:00Z", "recebido_ate": "2026-12-02T03:00:00Z"},
    {"fase": 3, "recebido_desde": "2026-12-01T03:00:00", "recebido_ate": "2026-12-02T03:00:00Z"},
    {"fase": 3, "recebido_desde": "2026-12-01T03:00:00Z", "recebido_ate": "2026-12-02T03:00:00"},
    {"fase": 3, "recebido_desde": "2026-12-01T03:00:00", "recebido_ate": "2026-12-02T03:00:00"},
    {"fase": 3, "recebido_desde": "2026-12-02T03:00:00Z", "recebido_ate": "2026-12-01T03:00:00Z"},
    {"desvio_atual": "banana"},
])
def test_filtros_invalidos_422(operacao, parametros):
    assert operacao.get("lotes", params=parametros, headers=headers()).status_code == 422


@pytest.mark.parametrize("temperatura,esperado", [(0, 1), (5, 0), (10, 0), (11, 1), (None, 0)])
def test_desvio_limites_zero_sem_leitura_e_uniao(operacao, banco, temperatura, esperado):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    with banco() as sessao:
        registro = sessao.scalar(select(LoteOperacional))
        registro.temp_min_c, registro.temp_max_c, registro.pendente = 5, 10, True
        sessao.commit()
    if temperatura is not None:
        post(operacao, f"sensores/{fonte}/leituras", {"entryId": 1, "measuredAt": utc_depois(passado, 45),
                                                    "temperature": temperatura})
    resumo = obter(operacao, "painel/resumo")
    assert resumo["exceptions"] == {"temperature": esperado, "dispatchPending": 1, "distinctLots": 1}
    assert len(obter(operacao, "lotes?desvio_atual=true")) == esperado
    assert len(obter(operacao, "lotes?atencao=true&despacho_pendente=true")) == 1
    assert len(obter(operacao, "lotes?desvio_atual=true&despacho_pendente=true")) == esperado


def test_ultima_temperatura_e_recebimento_respeitam_recorte(operacao, banco):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    convite = compartilhar(operacao, lote, ["consultar"])
    for entrada, segundos, temperatura in [(1, 45, 8), (2, 80, 40)]:
        post(operacao, f"sensores/{fonte}/leituras", {"entryId": entrada, "measuredAt": utc_depois(passado, segundos),
                                                    "temperature": temperatura})
    with banco() as sessao:
        comp = sessao.get(CompartilhamentoLote, convite["id"])
        comp.inicio_dados = datetime.fromisoformat(utc_depois(passado, 40)).replace(tzinfo=None)
        comp.fim_dados = datetime.fromisoformat(utc_depois(passado, 60)).replace(tzinfo=None)
        registro = sessao.scalar(select(LoteOperacional))
        registro.temp_min_c, registro.temp_max_c = 5, 10
        sessao.commit()
    assert obter(operacao, "painel/resumo", empresa=1)["exceptions"]["temperature"] == 1
    assert obter(operacao, "painel/resumo", empresa=2)["exceptions"]["temperature"] == 0
    assert obter(operacao, "lotes?desvio_atual=true", empresa=2) == []
    with banco() as sessao:
        registro = sessao.scalar(select(LoteOperacional))
        registro.fase, registro.recebido_em = 3, datetime.now(timezone.utc).replace(tzinfo=None)
        sessao.commit()
    assert obter(operacao, "painel/resumo", empresa=2)["cycleTotal"] == 0
    assert obter(operacao, "painel/resumo", empresa=1)["cycleTotal"] == 1


@pytest.mark.parametrize("rota", ["painel/resumo", "painel/viagens"])
def test_autenticacao_permissao_empresa_obrigatorias(operacao, banco, rota):
    assert operacao.get(rota).status_code == 401
    # Um único vínculo é selecionado pelo contexto existente, sem agregar empresas.
    assert operacao.get(rota, headers={"Authorization": "Bearer pss_teste1"}).status_code == 200
    assert operacao.get(rota, headers={**headers(), "X-Empresa-ID": "3"}).status_code == 403
    with banco() as sessao:
        sessao.add(PermissoesPapel(empresa_id=1, papel="gestor", permissoes=["operar"]))
        sessao.get(Conta, 1).plataforma = True
        sessao.add(VinculoConta(empresa_id=3, conta_id=1, papel="administrador"))
        sessao.commit()
    assert operacao.get(rota, headers={"Authorization": "Bearer pss_teste1"}).status_code == 403
    assert operacao.get(rota, headers={**headers(), "Authorization": "Bearer pss_teste4"}).status_code == 403


def test_filtros_antes_da_pagina_e_excecoes_sem_herdar_dia(operacao, banco):
    criar_cenario(operacao)
    with banco() as sessao:
        modelo = sessao.scalar(select(LoteOperacional))
        modelo.pendente = True
        modelo.fase, modelo.recebido_em = 3, datetime(2020, 1, 1)
        for numero in range(2, 152):
            duplicar_lote(sessao, modelo, numero, fase=0, pendente=numero == 3)
        sessao.commit()
    resumo = obter(operacao, "painel/resumo")
    assert resumo["cycleTotal"] == 150
    assert resumo["exceptions"] == {"temperature": 0, "dispatchPending": 2, "distinctLots": 2}
    assert [l["id"] for l in obter(operacao, "lotes?atencao=true&limit=1&offset=1")] == ["PS-0001"]
    assert [l["id"] for l in obter(operacao, "lotes?despacho_pendente=true&fase=0&busca=PS-0003")] == ["PS-0003"]


def test_compartilhado_contado_uma_vez_e_revogacao(operacao, banco):
    (lote,), _, _, _, _ = criar_cenario(operacao)
    convite = compartilhar(operacao, lote, ["consultar"])
    with banco() as sessao:
        # A mesma identidade é alcançada pela titularidade e pela concessão.
        sessao.get(LoteOperacional, 1).empresa_id = 2
        vinculo = sessao.scalar(select(VinculoConta).where(VinculoConta.conta_id == 2))
        vinculo.papel = "administrador"
        sessao.commit()
    assert obter(operacao, "painel/resumo", empresa=2)["cycleTotal"] == 1
    with banco() as sessao:
        sessao.get(LoteOperacional, 1).empresa_id = 1
        sessao.get(CompartilhamentoLote, convite["id"]).expira_em = datetime(2020, 1, 1)
        sessao.commit()
    assert obter(operacao, "painel/resumo", empresa=2)["cycleTotal"] == 0


def test_fuso_invalido_nao_retorna_zeros_com_sucesso(operacao, banco):
    with banco() as sessao:
        sessao.add(PreferenciaConta(conta_id=1, nome="Perfil", fuso="Fuso/Inexistente"))
        sessao.commit()
    obter(operacao, "painel/resumo", codigo=422)
