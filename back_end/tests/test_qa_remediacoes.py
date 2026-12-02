"""Regressões de segurança vindas da auditoria de QA do PlantSync."""

from datetime import timedelta

from sqlalchemy import select

from auxiliares import criar_lote
from models.contas import Conta, Empresa
from models.operacao import LaudoOperacional
from models.tabelas import Lote
from services.datas import agora_utc, formatar_utc
from services.migracao_operacional import migrar_legado
from test_api_operacao import carregar, criar_cenario, obter, operacao, post, utc_depois
from test_contas_empresas import api_acessos, criar_empresa, headers, login


def test_recusa_de_integracao_audita_metadados_sem_revelar_segredo(api_acessos, caplog):
    api, empresa, _ = api_acessos
    admin = login(api)["token"]
    outra_empresa = criar_empresa(api, admin, "Outra empresa QA")
    dados = {
        "nome": "Integração QA",
        "permissoes": ["integrar", "consultar"],
        "expira_em": formatar_utc(agora_utc() + timedelta(days=1)),
        "recurso_tipo": "viagem",
        "recurso_id": "V-QA",
    }
    criacao = api.post("/api/v1/integracoes", headers=headers(admin), json=dados)
    assert criacao.status_code == 201
    integracao_id = criacao.json()["id"]
    segredo = criacao.json()["token"]
    assert api.get("/api/v1/contexto", headers=headers(segredo)).status_code == 200
    assert api.get("/api/v1/contexto", headers=headers(segredo, outra_empresa)).status_code == 403
    assert api.get("/api/v1/viagens/V-OUTRA-QA", headers=headers(segredo)).status_code == 404

    eventos = [registro.getMessage() for registro in caplog.records if registro.name == "plantsync.auditoria"]
    assert eventos == [
        f"integracao_restrita integracao_id={integracao_id} empresa_id={empresa} metodo=GET rota=/api/v1/contexto status=403",
        f"integracao_restrita integracao_id={integracao_id} empresa_id={empresa} metodo=GET rota=/api/v1/viagens/{{codigo}} status=404",
    ]
    assert segredo not in caplog.text and "V-OUTRA-QA" not in caplog.text


def test_espera_compartilhada_respeita_fim_da_concessao(operacao):
    (lote,), viagem, _, compartimento, passado = criar_cenario(operacao)
    carregar(operacao, lote, viagem, compartimento, utc_depois(passado, 60))
    convite = post(operacao, f"lotes/{lote['id']}/compartilhamentos", {
        "companyId": 2, "rights": ["consultar"],
        "from": passado, "to": utc_depois(passado, 120),
    }, codigo=201)
    post(operacao, f"compartilhamentos/{convite['id']}/aceitar", empresa=2)
    titular = obter(operacao, f"lotes/{lote['id']}")
    participante = obter(operacao, f"lotes/{lote['id']}", empresa=2)
    assert titular["waitMinutes"] > 1
    assert participante["waitMinutes"] == 1


def test_laudo_legado_privado_nao_pode_ser_armazenado_em_cache(cliente, cliente_sem_login, banco):
    lote = criar_lote(cliente)
    with banco() as sessao:
        token = sessao.get(Lote, lote["id"]).token_laudo
        empresa = Empresa(nome="Empresa QA")
        conta = Conta(nome="Conta QA", sal="sal-de-teste", senha_hash="hash-de-teste")
        sessao.add_all([empresa, conta])
        sessao.flush()
        migrar_legado(sessao, empresa.id, conta.id, 101)
        sessao.commit()

    rota = f"/api/laudos/{token}"
    valido = cliente_sem_login.get(rota)
    assert valido.status_code == 200
    assert "readings" in valido.json()
    with banco() as sessao:
        sessao.scalar(select(LaudoOperacional)).revogado_em = agora_utc()
        sessao.commit()
    revogado = cliente_sem_login.get(rota)
    assert revogado.status_code == 404
    for resposta in (valido, revogado):
        assert resposta.headers.get("Cache-Control") == "no-store"
        assert resposta.headers.get("Referrer-Policy") == "no-referrer"
