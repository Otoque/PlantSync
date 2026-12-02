"""Revisão independente: arquivo preserva evidência e não transfere identidades."""

import pytest
from datetime import datetime
from sqlalchemy import func, select

from models.operacao import EventoLote, LaudoOperacional, LeituraFonte, LoteOperacional, RevisaoLaudo
from test_api_operacao import criar_cenario, headers, obter, operacao, post, utc_depois


def arquivar(cliente, recurso, versao, codigo=200):
    return post(cliente, recurso + "/arquivar", {"version": versao, "reason": "Revisão independente"}, codigo=codigo)


def test_arquivo_lote_preserva_evidencia_e_reserva_codigo(operacao, banco):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    post(operacao, f"sensores/{fonte}/leituras", {
        "entryId": 1, "measuredAt": utc_depois(passado, 45), "temperature": 10,
    })
    emitido = post(operacao, "lotes/1/laudo", {"reason": "Antes do arquivo"}, codigo=201)
    lote = obter(operacao, "lotes/1")
    with banco() as sessao:
        identidade = sessao.scalar(select(LoteOperacional).where(LoteOperacional.codigo == lote["id"]))
        id_anterior = identidade.id
        modelos = (LeituraFonte, EventoLote, LaudoOperacional, RevisaoLaudo)
        chaves = {modelo: list(sessao.execute(select(*modelo.__table__.primary_key.columns)).all())
                  for modelo in modelos}
    arquivar(operacao, f"lotes/{lote['id']}", lote["version"])
    resposta = operacao.post(f"lotes/{lote['id']}/confirmar-transferencia", headers=headers(),
                            json={"version": lote["version"] + 1})
    assert resposta.status_code == 409, resposta.text
    obter(operacao, f"publico/{lote['publicCode']}", codigo=404)
    obter(operacao, f"laudos/{emitido['token']}", codigo=404)
    with banco() as sessao:
        assert sessao.get(LoteOperacional, id_anterior) is not None
        assert all(list(sessao.execute(select(*modelo.__table__.primary_key.columns)).all()) == ids
                   for modelo, ids in chaves.items())
    fruta_id = obter(operacao, "frutas")[0]["id"]
    post(operacao, "lotes", {"id": lote["id"], "fruitId": fruta_id,
                "client": "Novo comprador", "destination": "Novo destino",
                "environmentId": lote["environmentId"]}, codigo=409)


@pytest.mark.parametrize("recurso,edicao", [
    ("ambientes", {"name": "Nome novo"}),
    ("sensores", {"name": "Nome novo"}),
    ("viagens", {"vehicle": "Veículo novo"}),
])
def test_edicao_isola_empresa_rejeita_campos_e_versao_obsoleta(operacao, recurso, edicao):
    (lote,), viagem, fonte, _, _ = criar_cenario(operacao)
    identidade = {"ambientes": lote["environmentId"], "sensores": fonte, "viagens": viagem["id"]}[recurso]
    lista = obter(operacao, recurso)
    atual = next(item for item in lista if item["id"] == identidade)
    rota = f"{recurso}/{identidade}"
    dados = {**edicao, "version": atual["version"], "reason": "Correção conferida"}
    for corpo, empresa, status in [(dados, 3, 404), ({**dados, "empresa_id": 3}, 1, 422),
                                    ({**dados, "version": atual["version"] + 100}, 1, 409)]:
        resposta = operacao.patch(rota, headers=headers(empresa), json=corpo)
        assert resposta.status_code == status, resposta.text
    assert next(item for item in obter(operacao, recurso) if item["id"] == identidade) == atual


def test_sensor_arquivado_nao_recebe_leitura_nem_novo_vinculo(operacao, banco):
    (lote,), _, fonte, _, passado = criar_cenario(operacao)
    sensor = next(item for item in obter(operacao, "sensores") if item["id"] == fonte)
    arquivar(operacao, f"sensores/{fonte}", sensor["version"])
    for rota, dados in [(f"sensores/{fonte}/leituras", {"entryId": 5,
                         "measuredAt": utc_depois(passado, 50), "temperature": 10}),
                        (f"sensores/{fonte}/vincular", {"environmentId": lote["environmentId"]}),
                        ("sincronizar", {"sensorId": fonte})]:
        resposta = operacao.post(rota, headers=headers(), json=dados)
        assert resposta.status_code in {404, 409}, resposta.text
    with banco() as sessao:
        assert sessao.scalar(select(func.count()).select_from(LeituraFonte)) == 0


def test_canal_reutilizado_nao_herda_amostras(operacao, banco):
    antigo = post(operacao, "sensores", {"name": "Placa removida", "type": "thingspeak",
                                        "channel": 987654321}, codigo=201)
    with banco() as sessao:
        sessao.add(LeituraFonte(fonte_id=antigo["id"], entry_id=1, data_hora=datetime(2026, 1, 1),
                              recebida_em=datetime(2026, 1, 1), temperatura_c=8))
        sessao.commit()
    antigo = next(item for item in obter(operacao, "sensores") if item["id"] == antigo["id"])
    arquivar(operacao, f"sensores/{antigo['id']}", antigo["version"])
    novo = post(operacao, "sensores", {"name": "Placa removida", "type": "thingspeak",
                                      "channel": 987654321}, codigo=201)
    assert novo["id"] != antigo["id"]
    assert novo["latestAt"] is None
    assert all(item["id"] != antigo["id"] for item in obter(operacao, "sensores"))
    historia = obter(operacao, f"cadastros/sensor/{antigo['id']}/historico")
    assert historia["items"][0]["action"] == "arquivar"
    assert historia["items"][0]["before"]["canal"] == 987654321
    assert historia["items"][0]["after"]["canal"] is None
    assert historia["items"][0]["after"]["archived"] is True


def test_arquivo_viagem_revoga_integracao_e_bloqueia_posicao(operacao):
    _, viagem, _, _, _ = criar_cenario(operacao)
    arquivar(operacao, "viagens/V-1", viagem["version"])
    resposta = operacao.get("viagens/V-1", headers=headers(integracao=True))
    assert resposta.status_code == 401, resposta.text
    resposta = operacao.post("viagens/V-1/rastreio/iniciar", headers=headers(), json={"source": "celular"})
    assert resposta.status_code in {404, 409}, resposta.text
    post(operacao, "viagens", {"id": "V-1", "vehicle": "Outro", "carrier": "Outra",
                               "responsible": "Outro"}, codigo=409)


def test_arquivo_ambiente_ocupado_falha_sem_alterar_versao_ou_historico(operacao):
    (lote,), _, _, _, _ = criar_cenario(operacao)
    ambiente = next(item for item in obter(operacao, "ambientes") if item["id"] == lote["environmentId"])
    antes = obter(operacao, f"cadastros/ambiente/{ambiente['id']}/historico")
    arquivar(operacao, f"ambientes/{ambiente['id']}", ambiente["version"], codigo=409)
    assert next(item for item in obter(operacao, "ambientes") if item["id"] == ambiente["id"]) == ambiente
    assert obter(operacao, f"cadastros/ambiente/{ambiente['id']}/historico") == antes


def test_arquivo_idempotente_nao_duplica_auditoria(operacao):
    ambiente = post(operacao, "ambientes", {"name": "Reserva", "type": "camara"}, codigo=201)
    dados = {"version": ambiente["version"], "reason": "Câmara retirada"}
    rota = f"ambientes/{ambiente['id']}/arquivar"
    primeiro = post(operacao, rota, dados, chave="arquivo-unico")
    assert post(operacao, rota, dados, chave="arquivo-unico") == primeiro
    post(operacao, rota, {**dados, "reason": "Outro motivo"}, chave="arquivo-unico", codigo=409)
    historia = obter(operacao, f"cadastros/ambiente/{ambiente['id']}/historico")
    assert sum(item["action"] == "arquivar" for item in historia["items"]) == 1
    novo = post(operacao, "ambientes", {"name": "Reserva", "type": "camara"}, codigo=201)
    assert novo["id"] != ambiente["id"]
    assert novo["lotIds"] == []
    assert novo["sensorId"] is None
    arquivos = obter(operacao, "cadastros/ambiente?archived=true")
    assert [item["id"] for item in arquivos] == [ambiente["id"]]
    assert arquivos[0]["name"] == "Reserva"
    assert obter(operacao, "cadastros/ambiente?archived=true", empresa=3) == []


def test_vinculo_sensor_auditado_rejeita_versao_obsoleta(operacao):
    _, _, fonte, compartimento, _ = criar_cenario(operacao)
    antes = next(item for item in obter(operacao, "sensores") if item["id"] == fonte)
    dados = {"version": antes["version"], "reason": "Reposicionamento conferido",
             "environmentId": compartimento}
    rota = f"sensores/{fonte}/vincular"
    depois = post(operacao, rota, dados, chave="vinculo-conferido")
    assert depois["environmentId"] == compartimento
    assert post(operacao, rota, dados, chave="vinculo-conferido") == depois
    post(operacao, rota, dados, codigo=409)
    historia = obter(operacao, f"cadastros/sensor/{fonte}/historico")
    alteracoes = [item for item in historia["items"] if item["action"] == "vincular"]
    assert len(alteracoes) == 1
    evento = alteracoes[0]
    assert evento["reason"] == "Reposicionamento conferido"
    assert evento["before"]["links"][0]["fim"] is None
    assert evento["after"]["links"][0]["fim"] is not None
    assert evento["after"]["links"][-1]["ambiente_id"] == compartimento
