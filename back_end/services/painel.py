"""Projeções internas do ciclo e da frota, sempre no acesso vigente."""

import base64
import hashlib
import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import literal, or_, select, union_all

from models.operacao import LeituraFonte, PosicaoViagem, Viagem
from models.preferencias import PreferenciaConta
from services.acessos import exigir
from services.cadastros import filtro_ativos
from services.datas import agora_utc
from services.operacao_acesso import concessao, erro, escopo, instante, lotes_visiveis, utc
from services.operacao_monitoramento import consulta_leituras
from services.operacao_viagens import LotesPrecarregados, consulta_posicoes, lotes_da_rota, viagem_propria


def horario_visivel(data, comp):
    return data if data is not None and (not comp or (
        (not comp.inicio_dados or data >= comp.inicio_dados) and
        (not comp.fim_dados or data < comp.fim_dados)
    )) else None


def ultimas_temperaturas(sessao, lotes):
    """Agrupa buscas escalares escopadas, sem materializar/analisar histórico."""
    temperaturas = {}
    for inicio in range(0, len(lotes), 100):
        consultas = [select(literal(lote.id).label("lote_id"),
                            consulta_leituras(lote, comp).with_only_columns(LeituraFonte.temperatura_c)
                            .order_by(LeituraFonte.data_hora.desc(), LeituraFonte.entry_id.desc())
                            .limit(1).scalar_subquery().label("temperatura"))
                     for lote, comp in lotes[inicio:inicio + 100]]
        temperaturas.update(sessao.execute(union_all(*consultas)).all())
    return temperaturas


def condicoes(lote, ultima):
    desvio = ultima is not None and (ultima < lote.temp_min_c or ultima > lote.temp_max_c)
    return desvio, bool(lote.pendente)


def filtrar_lotes(sessao, ctx, *, fase=None, busca=None, recebido_desde=None, recebido_ate=None,
                  desvio_atual=None, despacho_pendente=None, atencao=None):
    exigir(ctx, "consultar")
    if (recebido_desde is None) != (recebido_ate is None):
        erro(422, "Informe os dois limites do recebimento.")
    if recebido_desde is not None:
        recebido_desde, recebido_ate = instante(recebido_desde), instante(recebido_ate)
        if fase != 3 or recebido_ate <= recebido_desde:
            erro(422, "O período de recebimento exige fase 3 e fim posterior ao início.")
    resultado = []
    lotes = [(lote, concessao(sessao, ctx, lote)) for lote in lotes_visiveis(sessao, ctx, fase=fase, busca=busca)]
    filtrar_condicoes = any(valor is not None for valor in (desvio_atual, despacho_pendente, atencao))
    temperaturas = ultimas_temperaturas(sessao, lotes) if filtrar_condicoes else {}
    for lote, comp in lotes:
        if recebido_desde is not None:
            recebido = horario_visivel(lote.recebido_em, comp)
            if recebido is None or not recebido_desde <= recebido < recebido_ate:
                continue
        if filtrar_condicoes:
            desvio, pendente = condicoes(lote, temperaturas[lote.id])
            if any(valor is not None and valor != atual for valor, atual in (
                (desvio_atual, desvio), (despacho_pendente, pendente), (atencao, desvio or pendente),
            )):
                continue
        resultado.append(lote)
    return resultado


def resumo(sessao, ctx):
    exigir(ctx, "consultar")
    agora = agora_utc()
    preferencia = sessao.get(PreferenciaConta, ctx.conta.id) if ctx.conta else None
    nome_fuso = preferencia.fuso if preferencia else "America/Sao_Paulo"
    try:
        fuso = ZoneInfo(nome_fuso)
    except (ZoneInfoNotFoundError, ValueError):
        erro(422, "O fuso do perfil é inválido.")
    dia = agora.replace(tzinfo=timezone.utc).astimezone(fuso).date()
    inicio = datetime.combine(dia, time.min, fuso).astimezone(timezone.utc).replace(tzinfo=None)
    fim = datetime.combine(dia + timedelta(days=1), time.min, fuso).astimezone(timezone.utc).replace(tzinfo=None)
    fases = dict.fromkeys(("preparacao", "despacho", "transito", "recebido"), 0)
    temperaturas = pendencias = distintos = 0
    lotes = [(lote, concessao(sessao, ctx, lote)) for lote in lotes_visiveis(sessao, ctx)]
    temperaturas_atuais = ultimas_temperaturas(sessao, lotes)
    for lote, comp in lotes:
        desvio, pendente = condicoes(lote, temperaturas_atuais[lote.id])
        temperaturas += desvio
        pendencias += pendente
        distintos += desvio or pendente
        recebido = horario_visivel(lote.recebido_em, comp)
        if lote.fase == 3 and not (recebido and inicio <= recebido < fim):
            continue
        fases[tuple(fases)[lote.fase]] += 1
    ativos = sum(fases[chave] for chave in ("preparacao", "despacho", "transito"))
    return {"generatedAt": utc(agora), "period": {"timeZone": nome_fuso,
            "receivedFrom": utc(inicio), "receivedUntil": utc(fim)}, "phases": fases,
            "activeTotal": ativos, "cycleTotal": ativos + fases["recebido"],
            "exceptions": {"temperature": temperaturas, "dispatchPending": pendencias, "distinctLots": distintos}}


def codificar_cursor(corte, chave):
    dados = json.dumps([1, utc(corte), chave], separators=(",", ":")).encode()
    # Detecção de corrupção, sem credencial/sessão nova. Cursor nunca concede acesso.
    return base64.urlsafe_b64encode(dados + b"." + hashlib.sha256(dados).hexdigest()[:16].encode()).decode().rstrip("=")


def decodificar_cursor(cursor, agora):
    try:
        if not cursor or len(cursor) > 256:
            raise ValueError
        bruto = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        dados, soma = bruto.rsplit(b".", 1)
        versao, horario, chave = json.loads(dados)
        corte = instante(datetime.fromisoformat(horario))
        if (type(versao) is not int or versao != 1 or type(chave) is not int or chave < 1 or
                corte > agora or agora - corte > timedelta(minutes=15) or
                soma != hashlib.sha256(dados).hexdigest()[:16].encode() or
                codificar_cursor(corte, chave) != cursor):
            raise ValueError
        return corte, chave
    except (ValueError, TypeError, KeyError, UnicodeError):
        erro(422, "Cursor inválido ou expirado. Reinicie a consulta.")


def frota(sessao, ctx, limit=100, cursor=None):
    exigir(ctx, "consultar")
    agora = agora_utc()
    corte, chave = decodificar_cursor(cursor, agora) if cursor is not None else (agora, 0)
    lotes_precarregados = LotesPrecarregados(sessao, ctx)
    ids = lotes_precarregados.ids_viagens()
    filtros = [Viagem.id.in_(ids)]
    if ctx.papel != "cliente":
        filtros.append(Viagem.empresa_id == ctx.empresa.id)
    consulta = select(Viagem).where(or_(*filtros), filtro_ativos(Viagem, "viagem"),
                                    Viagem.criado_em <= corte).order_by(Viagem.id)
    elegiveis = []
    for viagem in sessao.scalars(consulta):
        if not escopo(ctx, "viagem", viagem.codigo):
            continue
        lotes = lotes_da_rota(sessao, ctx, viagem, lotes_precarregados)
        if not any(l.fase == 2 for l, _ in lotes):
            continue
        elegiveis.append((viagem, lotes))
    pagina = [(v, lotes) for v, lotes in elegiveis if v.id > chave][:limit + 1]
    selecionadas = pagina[:limit]
    consultas = [select(literal(viagem.id).label("viagem_id"),
                        consulta_posicoes(sessao, ctx, viagem, lotes).with_only_columns(PosicaoViagem.id)
                        .where(PosicaoViagem.medida_em <= corte)
                        .order_by(PosicaoViagem.medida_em.desc(), PosicaoViagem.id.desc())
                        .limit(1).scalar_subquery().label("posicao_id"))
                 for viagem, lotes in selecionadas]
    ultimas = dict(sessao.execute(union_all(*consultas)).all()) if consultas else {}
    posicoes = {p.id: p for p in sessao.scalars(select(PosicaoViagem).where(
        PosicaoViagem.id.in_([p for p in ultimas.values() if p is not None])))} if ultimas else {}
    items = []
    for viagem, lotes in selecionadas:
        propria = viagem_propria(ctx, viagem)
        ultima = posicoes.get(ultimas.get(viagem.id))
        destinos = list(dict.fromkeys(l.destino for l, _ in lotes if l.destino))
        items.append({"id": viagem.codigo, "vehicle": viagem.veiculo if propria else None,
                      "origin": viagem.origem if propria else None,
                      "destination": ", ".join(destinos) or None, "lotCount": len(lotes),
                      "latestPosition": {"latitude": ultima.latitude, "longitude": ultima.longitude,
                                         "accuracy": ultima.precisao, "measuredAt": utc(ultima.medida_em)} if ultima else None})
    return {"items": items, "total": len(elegiveis), "limit": limit, "asOf": utc(corte),
            "nextCursor": codificar_cursor(corte, pagina[limit - 1][0].id) if len(pagina) > limit else None}
