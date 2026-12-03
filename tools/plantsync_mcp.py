"""Ferramentas MCP locais para a API operacional do PlantSync."""

from enum import Enum
import json
import os
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
import requests


CONSULTAS = {
    "resumo": "/painel/resumo",
    "frota": "/painel/viagens",
    "frutas": "/frutas",
    "ambientes": "/ambientes",
    "sensores": "/sensores",
    "lotes": "/lotes",
    "lote": "/lotes/{id}",
    "medicoes": "/lotes/{id}/leituras",
    "historico_lote": "/lotes/{id}/historico",
    "laudo": "/lotes/{id}/laudo",
    "revisoes_laudo": "/lotes/{id}/laudo/revisoes",
    "viagens": "/viagens",
    "viagem": "/viagens/{id}",
    "posicoes": "/viagens/{id}/posicoes",
    "alertas": "/alertas",
}
OPERACOES = {
    "editar_lote": ("PATCH", "/lotes/{id}"),
    "despachar_viagem": ("POST", "/viagens/{id}/despachar"),
    "registrar_leitura": ("POST", "/sensores/{id}/leituras"),
    "iniciar_rastreio": ("POST", "/viagens/{id}/rastreio/iniciar"),
    "registrar_posicao": ("POST", "/viagens/{id}/posicoes"),
    "encerrar_rastreio": ("POST", "/viagens/{id}/rastreio/encerrar"),
    "sincronizar_sensores": ("POST", "/sincronizar"),
    "tratar_alerta": ("POST", "/alertas/{id}/tratar"),
}
Consulta = Enum("Consulta", {nome.upper(): nome for nome in CONSULTAS}, type=str)
Operacao = Enum("Operacao", {nome.upper(): nome for nome in OPERACOES}, type=str)
Etapa = Literal["preparar", "carregar", "despachar", "receber", "retornar",
                "validar-despacho", "confirmar-transferencia"]
Identificador = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")]
Chave = Annotated[str, Field(pattern=r"^[!-~]{1,128}$")]
Versao = Annotated[int, Field(ge=1)]
Parametros = dict[str, str | int | bool]


def caminho_da_rota(modelo: str, identificador: str | None) -> str:
    if "{id}" not in modelo:
        if identificador is not None:
            raise ToolError("Esta operação não usa identificador na rota.")
        return modelo
    if identificador is None or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", identificador):
        raise ToolError("Informe o identificador do recurso.")
    return modelo.format(id=identificador)


def validar_url(url: str) -> str:
    partes = urlsplit(url)
    loopback = partes.hostname in ("127.0.0.1", "localhost", "::1")
    if (not partes.hostname or partes.username is not None or partes.password is not None
            or partes.path not in ("", "/") or partes.query or partes.fragment
            or not (partes.scheme == "https" or (partes.scheme == "http" and loopback))):
        raise ValueError("Configure a origem da API com HTTPS ou HTTP em loopback.")
    return url.rstrip("/")


class PlantSyncAPI:
    def __init__(self, origem: str, token: str, empresa_id: str | None = None):
        self.origem = validar_url(origem)
        if not re.fullmatch(r"psi_[A-Za-z0-9_-]+", token):
            raise ValueError("Configure uma credencial de integração do PlantSync.")
        if empresa_id and not re.fullmatch(r"[1-9][0-9]{0,18}", empresa_id):
            raise ValueError("Configure um identificador numérico de empresa.")
        self.token = token
        self.empresa_id = empresa_id

    def chamar(self, metodo: str, rota: str, *, params=None, dados=None, chave: str | None = None):
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if self.empresa_id:
            headers["X-Empresa-ID"] = self.empresa_id
        if chave is not None:
            headers["Idempotency-Key"] = chave
        try:
            with requests.Session() as sessao:
                sessao.trust_env = False
                resposta = sessao.request(metodo, self.origem + "/api/v1" + rota, headers=headers,
                                          params=params, json=dados, timeout=(4, 30),
                                          allow_redirects=False)
        except requests.RequestException:
            raise ToolError("A API do PlantSync está indisponível.") from None

        status = resposta.status_code
        if 300 <= status < 400:
            raise ToolError("O MCP recusou um redirecionamento da API.")
        if status == 204:
            return {"status": status}
        try:
            bruto = resposta.json()
            seguro = json.loads(json.dumps(bruto, ensure_ascii=False).replace(self.token, "[credencial omitida]"))
        except ValueError:
            raise ToolError(f"PlantSync HTTP {status}: a resposta não contém JSON válido.") from None
        if status >= 400:
            mensagem = (seguro.get("erro") or seguro.get("detail")) if isinstance(seguro, dict) else None
            detalhe = mensagem[:300] if isinstance(mensagem, str) else "operação recusada ou indisponível."
            raise ToolError(f"PlantSync HTTP {status}: {detalhe}")
        return seguro


def criar_servidor(api: PlantSyncAPI) -> MCPServer:
    mcp = MCPServer("PlantSync", instructions="Use limites_credencial para conhecer o acesso efetivo. "
                    "Use as ferramentas de escrita somente para ações autorizadas pelo operador.")
    leitura = ToolAnnotations(readOnlyHint=True)
    escrita = ToolAnnotations(readOnlyHint=False, destructiveHint=True)

    @mcp.tool(annotations=leitura)
    def limites_credencial():
        """Informa empresa, permissões, validade e recurso da credencial em uso."""
        contexto = api.chamar("GET", "/contexto")
        if not isinstance(contexto, dict) or not contexto.get("integracao") or not contexto.get("empresa"):
            raise ToolError("A API não retornou os limites da integração. Atualize o PlantSync.")
        return {"empresa": contexto["empresa"], "integracao": contexto["integracao"]}

    @mcp.tool(annotations=leitura)
    def consultar_lote(codigo: Identificador):
        """Consulta fase, temperatura, monitoramento e referências de um lote autorizado."""
        return api.chamar("GET", caminho_da_rota("/lotes/{id}", codigo))

    @mcp.tool(annotations=leitura)
    def consultar_dados(consulta: Consulta, identificador: Identificador | None = None,
                        filtros: Parametros | None = None):
        """Consulta recursos operacionais. Use filtros como limit, offset, busca ou cursor conforme a API."""
        rota = caminho_da_rota(CONSULTAS[consulta.value], identificador)
        return api.chamar("GET", rota, params=filtros)

    @mcp.tool(annotations=escrita)
    def criar_lote(dados: dict, chave: Chave):
        """Cria um lote. Dados: fruitId, client, destination, environmentId e campos opcionais da API.

        Para repetir o mesmo comando, mantenha a chave e o corpo.
        """
        return api.chamar("POST", "/lotes", dados=dados, chave=chave)

    @mcp.tool(annotations=escrita)
    def avancar_etapa(codigo: Identificador, etapa: Etapa, versao: Versao, chave: Chave,
                      dados: dict | None = None):
        """Registra uma etapa operacional. Consulte o lote antes para obter a versão e as ações válidas."""
        rota = caminho_da_rota("/lotes/{id}", codigo) + "/" + etapa
        return api.chamar("POST", rota, dados={**(dados or {}), "version": versao}, chave=chave)

    @mcp.tool(annotations=escrita)
    def executar_operacao(operacao: Operacao, chave: Chave, identificador: Identificador | None = None,
                          dados: dict | None = None):
        """Registra uma operação permitida de lote, viagem, rastreio, sensor ou alerta.

        Use os nomes de campos da API. Inclua version no corpo quando a operação for versionada.
        """
        metodo, modelo = OPERACOES[operacao.value]
        return api.chamar(metodo, caminho_da_rota(modelo, identificador), dados=dados or {}, chave=chave)

    return mcp


def main():
    try:
        api = PlantSyncAPI(os.environ.get("PLANTSYNC_MCP_API_URL", "http://127.0.0.1:8000"),
                           os.environ.get("PLANTSYNC_MCP_TOKEN", ""),
                           os.environ.get("PLANTSYNC_MCP_EMPRESA_ID"))
    except ValueError as erro:
        raise SystemExit(str(erro)) from None
    criar_servidor(api).run()


if __name__ == "__main__":
    main()
