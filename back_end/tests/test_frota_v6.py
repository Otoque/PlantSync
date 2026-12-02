"""Frota V6: continuação estável e projeção estritamente autorizada."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select

from models.contas import Conta, Empresa, Integracao
from models.operacao import ArquivoCadastro, CompartilhamentoLote, FontePosicao, LoteOperacional, PosicaoViagem, Viagem
from services import painel
from services.acessos import Contexto
from services.operacao_viagens import LotesPrecarregados, lotes_da_rota
from test_api_operacao import (
    carregar, compartilhar, criar_cenario, headers, obter, operacao, post, utc_depois,
)
from test_painel_v6 import duplicar_lote


def preparar_transito(cliente):
    (lote,), viagem, fonte, compartimento, passado = criar_cenario(cliente)
    carregar(cliente, lote, viagem, compartimento, utc_depois(passado, 60))
    post(cliente, "viagens/V-1/despachar", {"effectiveAt": utc_depois(passado, 80)})
    return lote, viagem, passado


def gravar_posicao(sessao, viagem, medida, entrada, latitude=0):
    fonte = sessao.scalar(select(FontePosicao).where(FontePosicao.viagem_id == viagem.id))
    if fonte is None:
        fonte = FontePosicao(viagem_id=viagem.id, fonte="externa", ator="teste", autor_nome="Privado",
                             inicio=viagem.criado_em)
        sessao.add(fonte)
        sessao.flush()
    posicao = PosicaoViagem(viagem_id=viagem.id, fonte_id=fonte.id, fonte="externa", entrada=entrada,
                           medida_em=medida, recebida_em=datetime.now(timezone.utc).replace(tzinfo=None),
                           latitude=latitude, longitude=0, precisao=15)
    sessao.add(posicao)
    sessao.flush()
    return posicao


def test_101_viagens_cursor_sem_saltos_corte_e_projecao(operacao, banco):
    preparar_transito(operacao)
    with banco() as sessao:
        lote = sessao.scalar(select(LoteOperacional))
        viagem = sessao.scalar(select(Viagem))
        gravar_posicao(sessao, viagem, viagem.criado_em + timedelta(minutes=3), "origem")
        for numero in range(2, 102):
            outra = Viagem(codigo=f"V-{numero}", empresa_id=1, veiculo="Mesma placa", transportadora="T",
                           responsavel="Pessoa privada", origem="Origem", criado_em=viagem.criado_em)
            sessao.add(outra)
            sessao.flush()
            duplicar_lote(sessao, lote, numero, viagem_id=outra.id, parada_id=None)
        # Mais de um lote não duplica marcador.
        duplicar_lote(sessao, lote, 102)
        sessao.commit()
    primeira = operacao.get("painel/viagens", headers=headers())
    assert primeira.status_code == 200, primeira.text
    assert primeira.headers["Cache-Control"] == "no-store"
    dados = primeira.json()
    assert dados["total"] == 101 and len(dados["items"]) == 100
    assert dados["items"][0]["lotCount"] == 2
    assert dados["items"][1]["latestPosition"] is None
    assert set(dados["items"][0]) == {"id", "vehicle", "origin", "destination", "lotCount", "latestPosition"}
    assert set(dados["items"][0]["latestPosition"]) == {"latitude", "longitude", "accuracy", "measuredAt"}
    assert dados["items"][0]["latestPosition"]["latitude"] == 0
    with banco() as sessao:
        # Remoção na primeira página não desloca a chave da segunda.
        sessao.scalar(select(LoteOperacional).where(LoteOperacional.codigo == "PS-0002")).fase = 3
        ultima = sessao.scalar(select(Viagem).where(Viagem.codigo == "V-101"))
        corte = datetime.fromisoformat(dados["asOf"]).replace(tzinfo=None)
        gravar_posicao(sessao, ultima, corte + timedelta(seconds=1), "nova")
        nova = Viagem(codigo="V-NOVA", empresa_id=1, veiculo="Nova", transportadora="T", responsavel="P",
                      origem="O", criado_em=corte + timedelta(seconds=1))
        sessao.add(nova)
        sessao.flush()
        duplicar_lote(sessao, sessao.scalar(select(LoteOperacional)), 103, viagem_id=nova.id)
        sessao.commit()
    segunda = operacao.get("painel/viagens", params={"cursor": dados["nextCursor"]}, headers=headers())
    assert segunda.status_code == 200, segunda.text
    segunda = segunda.json()
    assert segunda["asOf"] == dados["asOf"] and segunda["total"] == 100
    assert [v["id"] for v in segunda["items"]] == ["V-101"]
    assert segunda["items"][0]["latestPosition"] is None and segunda["nextCursor"] is None
    assert obter(operacao, "painel/viagens", empresa=3)["total"] == 0


@pytest.mark.parametrize("ultimo_valido", [0, 19])
def test_compartilhamento_rota_janela_revogacao_metadados(operacao, banco, ultimo_valido):
    lote, _, passado = preparar_transito(operacao)
    convite = compartilhar(operacao, lote, ["consultar"])
    assert obter(operacao, "painel/viagens", empresa=2)["items"] == []
    with banco() as sessao:
        comp = sessao.get(CompartilhamentoLote, convite["id"])
        inicio = datetime.fromisoformat(utc_depois(passado, 100)).replace(tzinfo=None)
        fim = inicio + timedelta(seconds=20)
        comp.direitos, comp.inicio_dados, comp.fim_dados = ["consultar", "rota"], inicio, fim
        viagem = sessao.scalar(select(Viagem))
        for segundos in sorted({-1, 0, ultimo_valido, 20, 30}):
            gravar_posicao(sessao, viagem, inicio + timedelta(seconds=segundos), str(segundos), latitude=segundos)
        # Outro lote não concedido não deve aparecer no count ou destino.
        duplicar_lote(sessao, sessao.scalar(select(LoteOperacional)), 2, destino="Segredo")
        sessao.commit()
    resposta = obter(operacao, "painel/viagens", empresa=2)
    item = resposta["items"][0]
    assert resposta["total"] == 1 and item["lotCount"] == 1
    assert item["vehicle"] is None and item["origin"] is None
    assert item["destination"] == "Destino"
    assert item["latestPosition"]["latitude"] == ultimo_valido
    assert obter(operacao, "painel/viagens")["items"][0]["latestPosition"]["latitude"] == 30
    with banco() as sessao:
        sessao.get(CompartilhamentoLote, convite["id"]).revogado_em = datetime.now(timezone.utc).replace(tzinfo=None)
        sessao.commit()
    assert obter(operacao, "painel/viagens", empresa=2)["total"] == 0


@pytest.mark.parametrize("parametros", [{"limit": 0}, {"limit": 201}, {"cursor": "a"},
                                        {"cursor": "x" * 257}, {"cursor": ""}])
def test_limite_e_cursor_invalidos(operacao, parametros):
    assert operacao.get("painel/viagens", params=parametros, headers=headers()).status_code == 422


def test_cursor_adulterado_antigo_e_futuro(operacao):
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    valido = painel.codificar_cursor(agora, 1)
    for cursor in [valido[:-2] + "aa", painel.codificar_cursor(agora - timedelta(minutes=16), 1),
                   painel.codificar_cursor(agora + timedelta(minutes=1), 1), painel.codificar_cursor(agora, True)]:
        assert operacao.get("painel/viagens", params={"cursor": cursor}, headers=headers()).status_code == 422


def test_acesso_revalidado_entre_paginas(operacao, banco):
    lote, _, passado = preparar_transito(operacao)
    compartilhar(operacao, lote, ["consultar", "rota"])
    with banco() as sessao:
        modelo = sessao.scalar(select(LoteOperacional))
        viagem = Viagem(codigo="V-2", empresa_id=1, veiculo="V", transportadora="T", responsavel="R",
                        origem="O", criado_em=datetime.fromisoformat(passado).replace(tzinfo=None))
        sessao.add(viagem)
        sessao.flush()
        duplicar_lote(sessao, modelo, 2, viagem_id=viagem.id, parada_id=None)
        sessao.commit()
    segundo = compartilhar(operacao, {"id": "PS-0002"}, ["consultar", "rota"])
    pagina = obter(operacao, "painel/viagens?limit=1", empresa=2)
    assert pagina["nextCursor"] and pagina["total"] == 2
    with banco() as sessao:
        sessao.get(CompartilhamentoLote, segundo["id"]).direitos = ["consultar"]
        sessao.commit()
    resposta = operacao.get("painel/viagens", params={"limit": 1, "cursor": pagina["nextCursor"]}, headers=headers(2))
    assert resposta.status_code == 200, resposta.text
    assert resposta.json()["items"] == [] and resposta.json()["total"] == 1


@pytest.mark.parametrize("tipo", ["lote", "viagem"])
def test_arquivo_remove_frota(operacao, banco, tipo):
    preparar_transito(operacao)
    assert obter(operacao, "painel/viagens")["total"] == 1
    with banco() as sessao:
        sessao.add(ArquivoCadastro(tipo=tipo, recurso_id="1", empresa_id=1, documento={},
                                  arquivado_em=datetime.now(timezone.utc).replace(tzinfo=None)))
        sessao.commit()
    assert obter(operacao, "painel/viagens")["total"] == 0


def test_posicoes_futuras_e_desempate_id(operacao, banco):
    preparar_transito(operacao)
    with banco() as sessao:
        viagem = sessao.scalar(select(Viagem))
        medida = viagem.criado_em + timedelta(minutes=3)
        gravar_posicao(sessao, viagem, medida, "mesmo-instante1", latitude=1)
        gravar_posicao(sessao, viagem, medida, "mesmo-instante2", latitude=2)
        gravar_posicao(sessao, viagem, datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=1),
                       "futura", latitude=3)
        sessao.commit()
    assert obter(operacao, "painel/viagens")["items"][0]["latestPosition"]["latitude"] == 2


def test_integracao_recurso_nao_amplia_frota(operacao, banco):
    preparar_transito(operacao)
    with banco() as sessao:
        integracao = sessao.scalar(select(Integracao))
        integracao.permissoes = ["consultar"]
        integracao.recurso_tipo, integracao.recurso_id = "lote", "PS-0001"
        sessao.commit()
    # O contexto de um único lote não pode enumerar viagens nem seus metadados.
    assert obter(operacao, "painel/viagens", integracao=True)["total"] == 0
    assert obter(operacao, "painel/resumo", integracao=True)["cycleTotal"] == 1


@pytest.mark.parametrize("perfil", ["proprio", "cliente", "integracao_global", "integracao_lote", "integracao_viagem"])
def test_precarregamento_equivale_ao_caminho_original(operacao, banco, perfil):
    (primeiro, segundo), viagem, _, compartimento, passado = criar_cenario(operacao, segundo=True)
    for lote in (primeiro, segundo):
        carregar(operacao, lote, viagem, compartimento, utc_depois(passado, 60))
    post(operacao, "viagens/V-1/despachar", {"effectiveAt": utc_depois(passado, 80)})
    compartilhar(operacao, primeiro, ["consultar", "rota"])
    compartilhar(operacao, segundo, ["consultar"])
    with banco() as sessao:
        modelo = sessao.get(LoteOperacional, 1)
        terceiro = duplicar_lote(sessao, modelo, 3)
        duplicar_lote(sessao, modelo, 4)
        sessao.add(ArquivoCadastro(tipo="lote", recurso_id=str(terceiro.id), empresa_id=1,
                                  documento={}, arquivado_em=datetime.now(timezone.utc).replace(tzinfo=None)))
        sessao.commit()
    expirado = compartilhar(operacao, {"id": "PS-0004"}, ["consultar", "rota"])
    with banco() as sessao:
        sessao.get(CompartilhamentoLote, expirado["id"]).expira_em = datetime(2020, 1, 1)
        sessao.commit()
        cliente = perfil == "cliente"
        empresa = sessao.get(Empresa, 2 if cliente else 1)
        integracao = sessao.scalar(select(Integracao)) if perfil.startswith("integracao") else None
        if integracao:
            integracao.recurso_tipo = {"integracao_global": None, "integracao_lote": "lote",
                                      "integracao_viagem": "viagem"}[perfil]
            integracao.recurso_id = "PS-0001" if perfil == "integracao_lote" else "V-1" if perfil == "integracao_viagem" else None
        ctx = Contexto(None if integracao else sessao.get(Conta, empresa.id), empresa,
                       "integracao" if integracao else "cliente" if cliente else "administrador",
                       frozenset({"consultar"}), integracao)
        viagem_db = sessao.get(Viagem, 1)
        cache = LotesPrecarregados(sessao, ctx)
        original = [(l.id, c.id if c else None) for l, c in lotes_da_rota(sessao, ctx, viagem_db)]
        carregado = [(l.id, c.id if c else None) for l, c in lotes_da_rota(sessao, ctx, viagem_db, cache)]
        assert carregado == original
        esperado = {"proprio": [4, 2, 1], "cliente": [1], "integracao_global": [4, 2, 1],
                    "integracao_lote": [1], "integracao_viagem": []}[perfil]
        assert [identificador for identificador, _ in carregado] == esperado
        if perfil != "integracao_viagem":
            with pytest.raises(ValueError):
                lotes_da_rota(sessao, ctx, viagem_db, [modelo])
            outro_ctx = Contexto(ctx.conta, ctx.empresa, ctx.papel, ctx.permissoes, ctx.integracao)
            with pytest.raises(ValueError):
                lotes_da_rota(sessao, outro_ctx, viagem_db, cache)


@pytest.mark.parametrize("quantidade", [100, 500])
def test_concessoes_compartilhadas_sao_carregadas_em_lote_por_pagina(operacao, banco, quantidade):
    preparar_transito(operacao)
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    with banco() as sessao:
        modelo = sessao.scalar(select(LoteOperacional))
        primeira = sessao.scalar(select(Viagem))
        lotes = [modelo]
        for numero in range(2, quantidade + 1):
            viagem = Viagem(codigo=f"V-{numero}", empresa_id=1, veiculo="Privado", transportadora="Privada",
                            responsavel="Privado", origem="Privada", criado_em=primeira.criado_em)
            sessao.add(viagem)
            sessao.flush()
            lotes.append(duplicar_lote(sessao, modelo, numero, viagem_id=viagem.id, parada_id=None))
        for lote in lotes:
            sessao.add(CompartilhamentoLote(lote_id=lote.id, empresa_id=2, direitos=["consultar", "rota"],
                                           criado_em=agora, aceito_em=agora, expira_em=agora + timedelta(hours=1)))
        sessao.commit()
    consultas = []
    def contar(_conexao, _cursor, comando, _parametros, _contexto, _muitos):
        consultas.append(comando)
    engine = banco.kw["bind"]
    event.listen(engine, "before_cursor_execute", contar)
    try:
        primeira = obter(operacao, "painel/viagens", empresa=2)
        assert primeira["total"] == quantidade
        assert all(item["vehicle"] is None and item["lotCount"] == 1 for item in primeira["items"])
        paginas = 1
        if primeira["nextCursor"]:
            # Nova página precisa reconstruir autorização, sem reutilizar concessões anteriores.
            with banco() as sessao:
                comp = sessao.scalar(select(CompartilhamentoLote).where(CompartilhamentoLote.lote_id == 101))
                comp.revogado_em = agora
                sessao.commit()
            resposta = operacao.get("painel/viagens", params={"cursor": primeira["nextCursor"]}, headers=headers(2))
            assert resposta.status_code == 200, resposta.text
            segunda = resposta.json()
            assert segunda["total"] == quantidade - 1
            assert "V-101" not in {item["id"] for item in segunda["items"]}
            paginas += 1
    finally:
        event.remove(engine, "before_cursor_execute", contar)
    # Um SELECT de concessões por página; +1 é a busca explícita do teste para revogar.
    concessoes = sum(comando.lstrip().startswith("SELECT operacao_compartilhamentos.") for comando in consultas)
    esperado = paginas + (1 if paginas > 1 else 0)
    print(f"{quantidade} viagens compartilhadas, {paginas} páginas: {concessoes} SELECTs de concessão, {len(consultas)} SQL totais")
    assert concessoes <= esperado


@pytest.mark.parametrize("alteracao", ["sem_consultar", "sem_rota", "revogado", "expirado", "nao_aceito"])
def test_cache_de_concessoes_preserva_gates_ao_usar(operacao, banco, alteracao):
    lote, _, _ = preparar_transito(operacao)
    convite = compartilhar(operacao, lote, ["consultar", "rota"])
    with banco() as sessao:
        ctx = Contexto(sessao.get(Conta, 2), sessao.get(Empresa, 2), "cliente", frozenset({"consultar"}))
        viagem = sessao.get(Viagem, 1)
        cache = LotesPrecarregados(sessao, ctx)
        comp = sessao.get(CompartilhamentoLote, convite["id"])
        if alteracao == "sem_consultar":
            comp.direitos = ["rota"]
        elif alteracao == "sem_rota":
            comp.direitos = ["consultar"]
        elif alteracao == "revogado":
            comp.revogado_em = datetime.now(timezone.utc).replace(tzinfo=None)
        elif alteracao == "expirado":
            comp.expira_em = datetime(2020, 1, 1)
        else:
            comp.aceito_em = None
        if alteracao == "sem_rota":
            assert lotes_da_rota(sessao, ctx, viagem, cache) == []
        else:
            with pytest.raises(HTTPException) as rejeicao:
                lotes_da_rota(sessao, ctx, viagem, cache)
            assert rejeicao.value.status_code == 404
        # O caminho original retorna vazio quando a concessão deixa de ser ativa,
        # ou404 quando ainda ativa mas não inclui consultar; ambos impedem exposição.
        if alteracao == "sem_consultar":
            with pytest.raises(HTTPException) as rejeicao_original:
                lotes_da_rota(sessao, ctx, viagem)
            assert rejeicao_original.value.status_code == 404
        else:
            assert lotes_da_rota(sessao, ctx, viagem) == []
