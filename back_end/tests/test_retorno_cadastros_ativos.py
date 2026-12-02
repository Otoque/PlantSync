"""Retorno de fase preserva os vínculos ativos e o histórico em recusas."""

import pytest
from datetime import datetime
from sqlalchemy import select

from models.operacao import EventoLote, LoteOperacional, Permanencia, Viagem
from test_api_operacao import carregar, criar_cenario, headers, obter, operacao, post, utc_depois


@pytest.mark.parametrize("arquivar_viagem,arquivar_ambiente", [(True, False), (False, True), (True, True)])
def test_retorno_recusa_destino_arquivado_sem_mudar_historico(operacao, banco, arquivar_viagem, arquivar_ambiente):
    (lote,), viagem, _, compartimento, passado = criar_cenario(operacao)
    lote = carregar(operacao, lote, viagem, compartimento, utc_depois(passado, 60))
    lote = post(operacao, f"lotes/{lote['id']}/despachar", {
        "version": lote["version"], "effectiveAt": utc_depois(passado, 80),
    })
    lote = post(operacao, f"lotes/{lote['id']}/receber", {
        "version": lote["version"], "effectiveAt": utc_depois(passado, 100),
    })
    if arquivar_viagem:
        atual = obter(operacao, "viagens/V-1")
        post(operacao, "viagens/V-1/arquivar", {"version": atual["version"], "reason": "Viagem encerrada"})
    if arquivar_ambiente:
        atual = next(a for a in obter(operacao, "ambientes") if a["id"] == compartimento)
        post(operacao, f"ambientes/{compartimento}/arquivar", {
            "version": atual["version"], "reason": "Compartimento retirado",
        })

    def retrato():
        with banco() as sessao:
            registro = sessao.scalar(select(LoteOperacional).where(LoteOperacional.codigo == lote["id"]))
            transporte = sessao.scalar(select(Viagem).where(Viagem.codigo == "V-1"))
            eventos = list(sessao.scalars(select(EventoLote.id).where(EventoLote.lote_id == registro.id)))
            periodos = [(p.id, p.inicio, p.fim, p.ambiente_id) for p in sessao.scalars(
                select(Permanencia).where(Permanencia.lote_id == registro.id).order_by(Permanencia.id)
            )]
            return registro.fase, registro.versao, registro.recebido_em, transporte.versao, eventos, periodos

    antes = retrato()
    resposta = operacao.post(f"lotes/{lote['id']}/retornar", headers=headers(), json={
        "version": lote["version"], "reason": "Corrigir recebimento",
        "effectiveAt": utc_depois(passado, 120),
    })
    assert resposta.status_code == 409, resposta.text
    assert "arquivado" in resposta.text
    assert retrato() == antes


@pytest.mark.parametrize("fase_inicial", [2, 3])
def test_retorno_permite_viagem_e_compartimento_ativos(operacao, banco, fase_inicial):
    (lote,), viagem, _, compartimento, passado = criar_cenario(operacao)
    lote = carregar(operacao, lote, viagem, compartimento, utc_depois(passado, 60))
    lote = post(operacao, f"lotes/{lote['id']}/despachar", {
        "version": lote["version"], "effectiveAt": utc_depois(passado, 80),
    })
    if fase_inicial == 3:
        lote = post(operacao, f"lotes/{lote['id']}/receber", {
            "version": lote["version"], "effectiveAt": utc_depois(passado, 100),
        })
    resultado = post(operacao, f"lotes/{lote['id']}/retornar", {
        "version": lote["version"], "reason": "Corrigir a etapa registrada",
        "effectiveAt": utc_depois(passado, 120),
    })
    assert resultado["phase"] == fase_inicial - 1
    assert resultado["environmentId"] == compartimento
    assert resultado["tripId"] == viagem["id"]
    assert resultado["version"] > lote["version"]
    assert resultado["receivedAt"] is None
    with banco() as sessao:
        registro = sessao.scalar(select(LoteOperacional).where(LoteOperacional.codigo == lote["id"]))
        periodos = list(sessao.scalars(select(Permanencia).where(
            Permanencia.lote_id == registro.id,
        ).order_by(Permanencia.id)))
        assert periodos[-1].fase == fase_inicial - 1
        assert periodos[-1].ambiente_id == compartimento
        assert periodos[-1].fim is None
        if fase_inicial == 2:
            assert periodos[-2].fim == periodos[-1].inicio
        else:
            recebido_em = datetime.fromisoformat(utc_depois(passado, 100)).replace(tzinfo=None)
            assert periodos[-2].fim == recebido_em
            assert periodos[-2].fim < periodos[-1].inicio
        evento = sessao.scalar(select(EventoLote).where(
            EventoLote.lote_id == registro.id,
        ).order_by(EventoLote.id.desc()))
        assert evento.tipo == "Retorno de fase"
        assert evento.motivo == "Corrigir a etapa registrada"
        assert evento.autor_nome == "Origem"
