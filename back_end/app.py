"""
API do PlantSync.

Para rodar (dentro da pasta back_end):
    uvicorn app:app --reload --port 8000

Documentacao interativa: http://localhost:8000/docs
Contrato completo: docs/api-contrato.md
"""

from contextlib import asynccontextmanager
import asyncio
import logging
from posixpath import normpath

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
# O FastAPI usa o HTTPException do Starlette por baixo. Tratando o do Starlette,
# pegamos tambem o 404 de rota inexistente, que o proprio FastAPI levanta.
from starlette.exceptions import HTTPException
from sqlalchemy import text

from config import (
    CORS_ORIGENS,
    PLANTSYNC_CHAVE_DISPOSITIVO,
    PLANTSYNC_EMPRESA_INICIAL,
    PLANTSYNC_SENHA,
    PLANTSYNC_USUARIO,
)
from controllers import autenticacao, catalogo, contas, dispositivo, dispositivos, frutas, laudos, lotes, monitoramento, operacao, preferencias
from models.banco import Base, SessaoLocal, engine
from models.contas import Conta
from models.migracoes import RegistroMigracao
from models import operacao as tabelas_operacao
from services.acessos import preparar_conta_inicial
from services.catalogo import garantir_identidades_padrao
from services.autenticacao import preparar_usuario_inicial
from services.dispositivo import avisar_se_a_chave_for_invalida
from services.erros import (
    ErroChaveDoDispositivo,
    ErroDeRegra,
    ErroDispositivoNaoConfigurado,
    ErroNaoAutenticado,
    ErroNaoEncontrado,
    ErroThingSpeak,
)
from services.frutas import cadastrar_frutas_iniciais
from services.sincronizacao_automatica import SincronizadorAutomatico


def garantir_colunas_2fa(eng):
    if eng.dialect.name == "sqlite":
        with eng.begin() as con:
            tabelas = [r[0] for r in con.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()]
            if "contas" in tabelas:
                colunas = [r[1] for r in con.execute(text("PRAGMA table_info(contas)")).fetchall()]
                if "totp_secret_encrypted" not in colunas:
                    con.execute(text("ALTER TABLE contas ADD COLUMN totp_secret_encrypted TEXT"))
                if "totp_enabled" not in colunas:
                    con.execute(text("ALTER TABLE contas ADD COLUMN totp_enabled BOOLEAN DEFAULT 0 NOT NULL"))
                if "totp_last_timestep" not in colunas:
                    con.execute(text("ALTER TABLE contas ADD COLUMN totp_last_timestep INTEGER"))


# Formato pedido pelo FastAPI para rodar algo quando o servidor liga:
# o que vem antes do yield roda ao ligar; o que viesse depois rodaria ao desligar.
@asynccontextmanager
async def ao_iniciar(app):
    """Cria as tabelas e as frutas iniciais e prepara o usuario de login."""
    garantir_colunas_2fa(engine)
    Base.metadata.create_all(engine)
    with SessaoLocal() as sessao:
        cadastrar_frutas_iniciais(sessao)
        garantir_identidades_padrao(sessao)
        preparar_usuario_inicial(sessao, PLANTSYNC_USUARIO, PLANTSYNC_SENHA)
        if PLANTSYNC_USUARIO and PLANTSYNC_SENHA and len(PLANTSYNC_SENHA.strip()) >= 12:
            preparar_conta_inicial(
                sessao, PLANTSYNC_USUARIO, PLANTSYNC_SENHA, PLANTSYNC_EMPRESA_INICIAL,
            )
            sessao.commit()
        app.state.legado_convertido = sessao.get(
            RegistroMigracao, "legado_para_operacao_v1",
        ) is not None
        app.state.operacao_inicializada = sessao.query(Conta.id).first() is not None
    avisar_se_a_chave_for_invalida(PLANTSYNC_CHAVE_DISPOSITIVO)
    sincronizador = SincronizadorAutomatico(SessaoLocal)
    app.state.sincronizador = sincronizador
    sincronizador.iniciar()
    try:
        yield
    finally:
        await asyncio.to_thread(sincronizador.parar)


app = FastAPI(title="PlantSync API", version="1.0", lifespan=ao_iniciar)
auditoria = logging.getLogger("plantsync.auditoria")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGENS,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type", "X-Empresa-ID", "Idempotency-Key"],
)

app.include_router(autenticacao.router)
app.include_router(frutas.router)
app.include_router(lotes.router)
app.include_router(monitoramento.router)
app.include_router(laudos.router)
app.include_router(dispositivo.router)
app.include_router(dispositivos.router)
app.include_router(contas.router)
app.include_router(preferencias.router)
app.include_router(catalogo.router)
app.include_router(operacao.router)


@app.middleware("http")
async def proteger_historico_convertido(request: Request, call_next):
    caminho = request.scope['path']
    prefixo = request.scope.get('root_path', '').rstrip('/')
    if prefixo and (caminho == prefixo or caminho.startswith(prefixo + '/')):
        caminho = caminho[len(prefixo):] or '/'
    normalizado = normpath('/' + caminho.replace('\\', '/').lstrip('/')).lower()
    if normalizado == '/mapas/publicos' or normalizado.startswith('/mapas/publicos/'):
        return JSONResponse(status_code=404, content={"erro": "Consulte a rota pela página pública do lote."},
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    acesso_legado = caminho.startswith("/api/") and not caminho.startswith("/api/v1/")
    consulta_publica = request.method in {"GET", "HEAD", "OPTIONS"} and (
        caminho in {"/api/saude", "/api/dispositivo/faixa"}
        or caminho.startswith(("/api/publico/", "/api/laudos/"))
    )
    operacao_ativa = getattr(app.state, "legado_convertido", False) or getattr(app.state, "operacao_inicializada", False)
    if operacao_ativa and acesso_legado and not consulta_publica:
        return JSONResponse(status_code=410, content={
            "erro": "Esta API foi substituída pela operação por empresa em /api/v1.",
        })
    resposta = await call_next(request)
    integracao = getattr(request.state, "integracao_auditavel", None)
    if integracao and resposta.status_code in (403, 404):
        integracao_id, empresa_id = integracao
        rota = getattr(request.scope.get("route"), "path", "indisponivel")
        auditoria.warning(
            "integracao_restrita integracao_id=%d empresa_id=%d metodo=%s rota=%s status=%d",
            integracao_id, empresa_id, request.method, rota, resposta.status_code,
        )
    # A API so devolve JSON: o navegador nao deve adivinhar o tipo nem abrir em iframe.
    resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
    resposta.headers.setdefault("X-Frame-Options", "DENY")
    if caminho.startswith(("/api/v1/", "/api/laudos/", "/api/publico/")):
        resposta.headers["Cache-Control"] = "no-store"
        resposta.headers["Referrer-Policy"] = "no-referrer"
    return resposta


# Todos os erros saem no formato do contrato: {"erro": "mensagem"}.

# Traducao dos erros mais comuns do FastAPI e do Pydantic, que vem em ingles.
# Erro que nao estiver aqui sai com a mensagem original.
MENSAGENS_HTTP = {
    404: "Rota não encontrada.",
    405: "Método não permitido nesta rota.",
}
MENSAGENS_VALIDACAO = {
    "missing": "campo obrigatório",
    "float_parsing": "precisa ser um número",
    "float_type": "precisa ser um número",
    "finite_number": "precisa ser um número finito",
    "int_parsing": "precisa ser um número inteiro",
    "string_type": "precisa ser um texto",
    "string_too_short": "não pode ficar vazio",
    "string_too_long": "texto longo demais",
    "string_pattern_mismatch": "formato inválido",
    "greater_than_equal": "valor abaixo do mínimo permitido",
    "less_than_equal": "valor acima do máximo permitido",
    "datetime_parsing": "data inválida (use o formato 2026-10-24T09:00:00Z)",
    "datetime_from_date_parsing": "data inválida (use o formato 2026-10-24T09:00:00Z)",
    "json_invalid": "JSON inválido",
}


def resposta_de_erro(codigo, mensagem):
    return JSONResponse(status_code=codigo, content={"erro": mensagem})


@app.exception_handler(ErroDeRegra)
def tratar_erro_de_regra(request: Request, erro: ErroDeRegra):
    return resposta_de_erro(400, str(erro))


@app.exception_handler(ErroNaoAutenticado)
def tratar_nao_autenticado(request: Request, erro: ErroNaoAutenticado):
    # O cabecalho WWW-Authenticate avisa qual tipo de login a API espera.
    resposta = resposta_de_erro(401, str(erro))
    resposta.headers["WWW-Authenticate"] = "Bearer"
    return resposta


@app.exception_handler(ErroChaveDoDispositivo)
def tratar_chave_do_dispositivo(request: Request, erro: ErroChaveDoDispositivo):
    return resposta_de_erro(401, str(erro))


@app.exception_handler(ErroDispositivoNaoConfigurado)
def tratar_dispositivo_nao_configurado(request: Request, erro: ErroDispositivoNaoConfigurado):
    return resposta_de_erro(503, str(erro))


@app.exception_handler(ErroNaoEncontrado)
def tratar_nao_encontrado(request: Request, erro: ErroNaoEncontrado):
    return resposta_de_erro(404, str(erro))


@app.exception_handler(ErroThingSpeak)
def tratar_erro_thingspeak(request: Request, erro: ErroThingSpeak):
    return resposta_de_erro(502, str(erro))


@app.exception_handler(HTTPException)
def tratar_erro_http(request: Request, erro: HTTPException):
    mensagem = MENSAGENS_HTTP.get(erro.status_code, erro.detail)
    resposta = resposta_de_erro(erro.status_code, mensagem)
    if erro.headers:
        resposta.headers.update(erro.headers)
    return resposta


@app.exception_handler(RequestValidationError)
def tratar_erro_validacao(request: Request, erro: RequestValidationError):
    """Mostra so o primeiro campo com problema. Ex.: "fruta: campo obrigatório"."""
    primeiro = erro.errors()[0]
    mensagem = MENSAGENS_VALIDACAO.get(primeiro["type"], primeiro["msg"])

    # JSON quebrado nao tem campo: o "loc" traz a posicao do caractere.
    if primeiro["type"] == "json_invalid":
        return resposta_de_erro(400, mensagem + ".")

    # "loc" e o caminho do campo, ex.: ["body", "faixa_segura", "temp_min_c"].
    # Tiramos o "body" e juntamos o resto com ponto: "faixa_segura.temp_min_c".
    partes = []
    for parte in primeiro["loc"]:
        if parte != "body":
            partes.append(str(parte))
    campo = ".".join(partes)
    return resposta_de_erro(400, f"{campo}: {mensagem}")


@app.get("/api/saude", tags=["saude"])
def saude():
    return {"status": "ok"}
