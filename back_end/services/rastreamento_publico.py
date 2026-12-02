"""Divulgação de posições somente ao concluir todos os participantes da viagem."""

from datetime import timedelta

from sqlalchemy import and_, func, or_, select

from models.operacao import LoteOperacional, Permanencia, PosicaoViagem
from services.datas import agora_utc
from services.operacao_acesso import utc


def rota_publica(sessao, lote, offset=0, limit=500):
    resultado = {'available': False, 'message': 'A rota fica disponível após a conclusão da viagem.',
                 'items': [], 'total': 0, 'offset': offset, 'limit': limit}
    agora = agora_utc()
    trechos = list(sessao.scalars(select(Permanencia).where(
        Permanencia.lote_id == lote.id, Permanencia.fase == 2, Permanencia.viagem_id.is_not(None),
    ).order_by(Permanencia.inicio, Permanencia.id)))
    if not trechos:
        resultado['message'] = 'Nenhum percurso de transporte registrado para este lote.'
        return resultado

    for viagem_id in {trecho.viagem_id for trecho in trechos}:
        historicos = select(Permanencia.lote_id).where(Permanencia.viagem_id == viagem_id)
        participantes = list(sessao.scalars(select(LoteOperacional).where(or_(
            LoteOperacional.viagem_id == viagem_id, LoteOperacional.id.in_(historicos),
        ))))
        if not participantes or any(p.fase != 3 or p.recebido_em is None or p.recebido_em > agora for p in participantes):
            return resultado
    if any(t.fim is None or t.fim > agora for t in trechos):
        return resultado

    consulta = select(PosicaoViagem).where(PosicaoViagem.medida_em <= agora, or_(*[
        and_(PosicaoViagem.viagem_id == t.viagem_id, PosicaoViagem.medida_em >= t.inicio,
             PosicaoViagem.medida_em < t.fim) for t in trechos
    ]))
    total = sessao.scalar(select(func.count()).select_from(consulta.subquery()))
    posicoes = sessao.scalars(consulta.order_by(PosicaoViagem.medida_em, PosicaoViagem.id).offset(offset).limit(limit))
    anterior = None
    for posicao in posicoes:
        mesmo_trecho = anterior is not None and any(
            t.viagem_id == anterior.viagem_id == posicao.viagem_id and
            t.inicio <= anterior.medida_em < t.fim and t.inicio <= posicao.medida_em < t.fim for t in trechos
        )
        quebra = (anterior is None or not mesmo_trecho or anterior.fonte_id != posicao.fonte_id or
                  posicao.medida_em - anterior.medida_em > timedelta(minutes=15))
        resultado['items'].append({'latitude': posicao.latitude, 'longitude': posicao.longitude,
            'accuracy': posicao.precisao, 'measuredAt': utc(posicao.medida_em), 'break': quebra})
        anterior = posicao
    resultado.update(available=True, total=total,
        message='Percurso registrado durante o transporte deste lote.' if total else 'Viagem concluída sem posições de transporte registradas.')
    return resultado
