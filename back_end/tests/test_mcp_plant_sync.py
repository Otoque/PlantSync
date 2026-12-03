"""Validação do MCP real por stdio contra uma API com banco descartável."""

import asyncio
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Thread

import pytest
from sqlalchemy import select

pytest.importorskip("mcp", reason="Instale tools/requirements-mcp.txt para testar o adaptador opcional.")

from controllers import contas
from mcp import Client, StdioServerParameters
from models.contas import Integracao
from models.operacao import EventoLote, LoteOperacional
from services.autenticacao import hash_do_token
from test_api_operacao import criar_cenario, operacao  # noqa: F401


ESCRITA = "psi_credencial_teste_operacao"
LEITURA = "psi_credencial_teste_leitura"
FERRAMENTA = Path(__file__).resolve().parents[2] / "tools" / "plantsync_mcp.py"


def test_stdio_respeita_escopo_e_executa_fluxo_idempotente(operacao, banco):
    operacao.app.include_router(contas.router)
    lotes, viagem, _, bau, _ = criar_cenario(operacao, segundo=True)
    fim = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    with banco() as sessao:
        sessao.add_all([
            Integracao(empresa_id=1, nome="Consulta", token_hash=hash_do_token(LEITURA),
                       expira_em=fim, permissoes=["consultar"], recurso_tipo="lote",
                       recurso_id=lotes[0]["id"]),
            Integracao(empresa_id=1, nome="Operação", token_hash=hash_do_token(ESCRITA),
                       expira_em=fim, permissoes=["consultar", "operar"]),
        ])
        sessao.commit()

    class Ponte(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def responder(self):
            if self.path == "/api/v1/lotes/PS-REDIRECT":
                self.send_response(302)
                self.send_header("Location", "/api/v1/lotes/PS-ECHO")
                self.end_headers()
                return
            if self.path == "/api/v1/lotes/PS-ECHO":
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"erro": self.headers["Authorization"]}).encode())
                return
            corpo = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            resultado = operacao.request(self.command, "http://testserver" + self.path, headers=dict(self.headers),
                                         content=corpo, follow_redirects=False)
            self.send_response(resultado.status_code)
            self.send_header("Content-Type", resultado.headers.get("content-type", "application/json"))
            self.end_headers()
            self.wfile.write(resultado.content)

        do_GET = do_POST = do_PATCH = responder

    with ThreadingHTTPServer(("127.0.0.1", 0), Ponte) as http:
        Thread(target=http.serve_forever, daemon=True).start()

        def cliente(token, empresa="1"):
            return Client(StdioServerParameters(command=sys.executable, args=[str(FERRAMENTA)], env={
                **os.environ, "PLANTSYNC_MCP_API_URL": f"http://127.0.0.1:{http.server_port}",
                "PLANTSYNC_MCP_TOKEN": token, "PLANTSYNC_MCP_EMPRESA_ID": empresa,
            }))

        async def rodar():
            async with cliente(LEITURA) as mcp:
                assert {tool.name for tool in (await mcp.list_tools()).tools} >= {
                    "limites_credencial", "consultar_lote", "consultar_dados",
                    "criar_lote", "avancar_etapa", "executar_operacao",
                }
                limite = await mcp.call_tool("limites_credencial", {})
                assert not limite.is_error
                assert lotes[0]["id"] in str(limite) and LEITURA not in str(limite)
                permitido = await mcp.call_tool("consultar_lote", {"codigo": lotes[0]["id"]})
                assert not permitido.is_error
                listagem = await mcp.call_tool("consultar_dados", {"consulta": "lotes", "filtros": {"limit": 1}})
                assert not listagem.is_error and lotes[0]["id"] in str(listagem) and lotes[1]["id"] not in str(listagem)
                vizinho = await mcp.call_tool("consultar_lote", {"codigo": lotes[1]["id"]})
                assert vizinho.is_error
                redirect = await mcp.call_tool("consultar_lote", {"codigo": "PS-REDIRECT"})
                assert redirect.is_error and "redirecionamento" in str(redirect)
                eco = await mcp.call_tool("consultar_lote", {"codigo": "PS-ECHO"})
                assert eco.is_error and "400" in str(eco) and LEITURA not in str(eco)
                escrita = await mcp.call_tool("avancar_etapa", {
                    "codigo": lotes[0]["id"], "etapa": "carregar", "versao": 1, "chave": "recusa"})
                assert escrita.is_error and "403" in str(escrita)

            async with cliente(ESCRITA) as mcp:
                p = {"dados": {"id": "PS-MCP-01", "fruitId": "uva", "client": "QA",
                     "destination": "QA", "environmentId": lotes[0]["environmentId"]},
                     "chave": "criar-mcp-01"}
                criado = await mcp.call_tool("criar_lote", p)
                assert not criado.is_error, str(criado)
                assert not (await mcp.call_tool("criar_lote", p)).is_error
                movimento = {"codigo": "PS-MCP-01", "etapa": "carregar", "versao": 1, "chave": "mover-01",
                             "dados": {"tripId": viagem["id"], "stopId": viagem["stops"][0]["id"],
                                       "environmentId": bau}}
                movido = await mcp.call_tool("avancar_etapa", movimento)
                assert not movido.is_error, str(movido)
                assert not (await mcp.call_tool("avancar_etapa", movimento)).is_error
                movimento["chave"] = "versao-antiga"
                assert (await mcp.call_tool("avancar_etapa", movimento)).is_error
                resposta = operacao.get("lotes/PS-MCP-01",
                                        headers={"Authorization": "Bearer " + ESCRITA})
                assert resposta.json()["phase"] == 1
                editado = await mcp.call_tool("executar_operacao", {"operacao": "editar_lote",
                    "identificador": "PS-MCP-01", "chave": "editar-01",
                    "dados": {"version": resposta.json()["version"], "client": "QA atualizado", "reason": "Ajuste QA"}})
                assert not editado.is_error and "QA atualizado" in str(editado), str(editado)

            async with cliente(ESCRITA, "2") as mcp:
                resultado = await mcp.call_tool("limites_credencial", {})
                assert resultado.is_error and "403" in str(resultado) and ESCRITA not in str(resultado)

            async with cliente(LEITURA) as mcp:
                with banco() as sessao:
                    credencial = sessao.scalar(select(Integracao).where(Integracao.token_hash == hash_do_token(LEITURA)))
                    credencial.revogado_em = datetime.now(timezone.utc).replace(tzinfo=None)
                    sessao.commit()
                resultado = await mcp.call_tool("consultar_lote", {"codigo": lotes[0]["id"]})
                assert resultado.is_error and "401" in str(resultado)

        try:
            asyncio.run(rodar())
        finally:
            http.shutdown()

    with banco() as sessao:
        lote_id = sessao.scalar(select(LoteOperacional.id).where(LoteOperacional.codigo == "PS-MCP-01"))
        eventos = list(sessao.scalars(select(EventoLote).where(EventoLote.lote_id == lote_id)))
        assert len(eventos) == 3
        assert all(evento.integracao_id is not None and evento.autor_id is None for evento in eventos)
