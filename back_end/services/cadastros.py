"""Correções e arquivos aditivos sem apagar identidades ou seus relacionamentos."""
from datetime import datetime
from secrets import token_hex

from sqlalchemy import String, select, update

from models.catalogo import CatalogoFruta
from models.contas import Integracao
from models.operacao import (Ambiente, ArquivoCadastro, CompartilhamentoLote, EventoCadastro, FonteSensor,
                             FontePosicao, LaudoOperacional, LoteOperacional,
                             Permanencia, Viagem, VinculoSensor)
from services.acessos import bloquear_empresa, exigir
from services.datas import agora_utc
from services.operacao_acesso import erro, utc

MODELOS = {'ambiente': Ambiente, 'sensor': FonteSensor, 'lote': LoteOperacional, 'viagem': Viagem}


def filtro_ativos(modelo, tipo):
    return ~select(ArquivoCadastro.recurso_id).where(
        ArquivoCadastro.tipo == tipo, ArquivoCadastro.recurso_id == modelo.id.cast(String),
    ).exists()


def arquivo(sessao, tipo, recurso_id):
    return sessao.get(ArquivoCadastro, (tipo, str(recurso_id)))


def exigir_ativo(sessao, tipo, recurso_id):
    if arquivo(sessao, tipo, recurso_id):
        erro(409, 'O cadastro está arquivado. Crie um novo registro para refazer o cadastro.')


def nome_historico(sessao, tipo, recurso_id, nome_atual):
    registro = arquivo(sessao, tipo, recurso_id)
    return registro.documento.get('nome', nome_atual) if registro else nome_atual


def retrato(registro):
    return {coluna.name: utc(valor) if isinstance(valor := getattr(registro, coluna.name), datetime) else valor
            for coluna in registro.__table__.columns if coluna.name != 'codigo_publico'}


def auditar(sessao, ctx, tipo, registro, acao, motivo, antes, depois):
    sessao.add(EventoCadastro(tipo=tipo, recurso_id=str(registro.id), empresa_id=ctx.empresa.id,
                             autor_id=ctx.conta.id, autor_nome=ctx.conta.nome, empresa_nome=ctx.empresa.nome,
                             acao=acao, motivo=motivo, efetivo_em=agora_utc(), registrado_em=agora_utc(),
                             anterior=antes, atual=depois))


def obter(sessao, ctx, tipo, identificador, escrita=True):
    exigir(ctx, 'operar' if escrita else 'consultar')
    if ctx.integracao:
        erro(403, 'A gestão de cadastros exige uma conta individual.')
    if escrita:
        bloquear_empresa(sessao, ctx.empresa.id)
    modelo = MODELOS.get(tipo)
    if modelo is None:
        erro(404, 'Cadastro indisponível.')
    if tipo in ('lote', 'viagem'):
        registro = sessao.scalar(select(modelo).where(modelo.codigo == str(identificador).upper()).execution_options(populate_existing=True))
    else:
        try:
            registro = sessao.get(modelo, int(identificador), populate_existing=True)
        except ValueError:
            registro = None
    if registro is None or registro.empresa_id != ctx.empresa.id or ctx.papel == 'cliente':
        erro(404, 'Cadastro indisponível.')
    if escrita:
        exigir_ativo(sessao, tipo, registro.id)
    return registro


def validar_edicao(registro, dados):
    if dados.get('version') is None or registro.versao != dados['version']:
        erro(409, 'O registro mudou. Recarregue os dados antes de continuar.')
    if not (dados.get('reason') or '').strip():
        erro(422, 'Informe o motivo da correção.')


def editar(sessao, ctx, tipo, identificador, dados):
    registro = obter(sessao, ctx, tipo, identificador)
    validar_edicao(registro, dados)
    antes = retrato(registro)
    campos = {'ambiente': {'name': 'nome', 'type': 'tipo'},
              'sensor': {'name': 'nome', 'channel': 'canal'},
              'viagem': {'vehicle': 'veiculo', 'carrier': 'transportadora', 'responsible': 'responsavel', 'origin': 'origem'}}[tipo]
    if tipo == 'sensor' and 'channel' in dados:
        if (registro.tipo == 'thingspeak') != (dados['channel'] is not None):
            erro(422, 'Informe um canal somente para fontes ThingSpeak.')
        if registro.canal != dados['channel']:
            # Leituras remotas usam (fonte_id, entry_id): um novo canal exige nova identidade.
            erro(409, 'Arquive o sensor e crie outro para trocar o canal sem misturar medições.')
    if tipo == 'ambiente' and dados.get('type', registro.tipo) != registro.tipo:
        if sessao.scalar(select(Permanencia.id).where(Permanencia.ambiente_id == registro.id).limit(1)):
            erro(409, 'O ambiente já tem histórico. Arquive e crie outro para mudar o tipo.')
    for campo, atributo in campos.items():
        if campo in dados:
            setattr(registro, atributo, dados[campo])
    registro.versao += 1
    sessao.flush()
    auditar(sessao, ctx, tipo, registro, 'editar', dados['reason'], antes, retrato(registro))
    return registro


def arquivar(sessao, ctx, tipo, identificador, dados):
    registro = obter(sessao, ctx, tipo, identificador)
    validar_edicao(registro, dados)
    antes = retrato(registro)
    agora = agora_utc()
    if tipo == 'ambiente':
        if sessao.scalar(select(Permanencia.id).where(Permanencia.ambiente_id == registro.id, Permanencia.fim.is_(None)).limit(1)):
            erro(409, 'Mova ou arquive os lotes presentes antes de arquivar o ambiente.')
        if sessao.scalar(select(VinculoSensor.id).where(VinculoSensor.ambiente_id == registro.id, VinculoSensor.fim.is_(None)).limit(1)):
            erro(409, 'Desvincule os sensores antes de arquivar o ambiente.')
    if tipo == 'viagem':
        if sessao.scalar(select(LoteOperacional.id).where(LoteOperacional.viagem_id == registro.id,
                         LoteOperacional.fase.in_([1, 2]), filtro_ativos(LoteOperacional, 'lote')).limit(1)):
            erro(409, 'Conclua ou arquive os lotes em transporte antes de arquivar a viagem.')
        sessao.execute(update(FontePosicao).where(FontePosicao.viagem_id == registro.id, FontePosicao.fim.is_(None))
                       .values(fim=agora, motivo_fim=dados['reason']))
    if tipo == 'sensor':
        sessao.execute(update(VinculoSensor).where(VinculoSensor.fonte_id == registro.id, VinculoSensor.fim.is_(None))
                       .values(fim=agora, removido_por=ctx.conta.nome))
        registro.canal = None
    if tipo == 'lote':
        sessao.execute(update(CompartilhamentoLote).where(CompartilhamentoLote.lote_id == registro.id,
                       CompartilhamentoLote.revogado_em.is_(None))
                       .values(revogado_em=agora, versao=CompartilhamentoLote.versao + 1))
        sessao.execute(update(Permanencia).where(Permanencia.lote_id == registro.id, Permanencia.fim.is_(None)).values(fim=agora))
        sessao.execute(update(LaudoOperacional).where(LaudoOperacional.lote_id == registro.id,
                       LaudoOperacional.revogado_em.is_(None)).values(revogado_em=agora))
    if tipo in ('sensor', 'ambiente'):
        registro.nome = f'__arquivado__{tipo}_{registro.id}_{token_hex(8)}'
    recurso_integracao = registro.codigo if tipo in ('viagem', 'lote') else str(registro.id)
    sessao.execute(update(Integracao).where(Integracao.empresa_id == ctx.empresa.id,
                   Integracao.recurso_tipo == tipo, Integracao.recurso_id == recurso_integracao,
                   Integracao.revogado_em.is_(None)).values(revogado_em=agora))
    registro.versao += 1
    sessao.add(ArquivoCadastro(tipo=tipo, recurso_id=str(registro.id), empresa_id=ctx.empresa.id,
                               documento=antes, arquivado_em=agora))
    sessao.flush()
    depois = {**antes, 'archived': True, 'versao': registro.versao}
    if tipo == 'sensor':
        depois['canal'] = None
    auditar(sessao, ctx, tipo, registro, 'arquivar', dados['reason'], antes, depois)
    return {'id': getattr(registro, 'codigo', registro.id), 'archived': True, 'version': registro.versao}


def historico(sessao, ctx, tipo, identificador, offset=0, limit=100):
    if tipo == 'fruta':
        exigir(ctx, 'consultar')
        if ctx.integracao:
            erro(403, 'O histórico exige uma conta individual.')
        from services.catalogo import fruta_disponivel
        registro = sessao.get(CatalogoFruta, (ctx.empresa.id, identificador))
        if registro is None:
            registro = fruta_disponivel(sessao, ctx.empresa.id, identificador)
    else:
        registro = obter(sessao, ctx, tipo, identificador, escrita=False)
    consulta = select(EventoCadastro).where(EventoCadastro.empresa_id == ctx.empresa.id,
               EventoCadastro.tipo == tipo, EventoCadastro.recurso_id == str(registro.id)).order_by(EventoCadastro.id.desc())
    from sqlalchemy import func
    total = sessao.scalar(select(func.count()).select_from(consulta.subquery()))
    return {'items': [{'id': e.id, 'action': e.acao, 'author': e.autor_nome, 'company': e.empresa_nome,
                      'reason': e.motivo, 'effectiveAt': utc(e.efetivo_em), 'recordedAt': utc(e.registrado_em),
                      'before': e.anterior, 'after': e.atual}
                     for e in sessao.scalars(consulta.offset(offset).limit(limit))],
            'total': total, 'offset': offset, 'limit': limit}


def listar_arquivados(sessao, ctx, tipo, offset=0, limit=100):
    exigir(ctx, 'consultar')
    if ctx.integracao or ctx.papel == 'cliente':
        erro(403, 'A consulta exige uma conta individual da empresa titular.')
    if tipo == 'fruta':
        registros = sessao.scalars(select(CatalogoFruta).where(CatalogoFruta.empresa_id == ctx.empresa.id,
                                  CatalogoFruta.ativo.is_(False)).order_by(CatalogoFruta.nome).offset(offset).limit(limit))
        return [{'id': f.id, 'name': f.nome, 'version': f.versao, 'archived': True} for f in registros]
    registros = sessao.scalars(select(ArquivoCadastro).where(ArquivoCadastro.empresa_id == ctx.empresa.id,
                              ArquivoCadastro.tipo == tipo).order_by(ArquivoCadastro.arquivado_em.desc())
                              .offset(offset).limit(limit))
    return [{'id': a.documento.get('codigo', int(a.recurso_id)),
             'name': a.documento.get('nome', a.documento.get('codigo', a.recurso_id)),
             'version': a.documento['versao'] + 1, 'archived': True} for a in registros]
