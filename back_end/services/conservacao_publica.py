"""Projeções explícitas de conservação para consultas sem autenticação."""


def campos_publicos(dados, campos):
    if not isinstance(dados, dict):
        return {}
    resultado = {}
    for campo in campos:
        if campo not in dados:
            continue
        valor = dados[campo]
        if isinstance(valor, (str, int, float, bool, type(None))):
            resultado[campo] = valor
    return resultado


def leitura_publica(dados):
    campos = ('data_hora', 'temperatura_c', 'umidade_pct', 'luminosidade_lux', 'fase', 'quebra')
    return campos_publicos(dados, campos)


def faixa_publica(dados):
    if isinstance(dados, list) and len(dados) == 2 and all(type(v) in (int, float) for v in dados):
        return list(dados)
    return []


def analise_publica(dados):
    dados = dados if isinstance(dados, dict) else {}
    resultado = campos_publicos(dados, (
        'metodo', 'amostras', 'amostras_fora_faixa', 'primeira_leitura', 'ultima_leitura',
        'temp_min_c', 'temp_max_c', 'temp_media_c', 'graus_hora_acima', 'graus_hora_abaixo',
        'nivel', 'nivel_acima', 'nivel_abaixo', 'recomendacao',
    ))
    resultado['temperatura_faixa'] = faixa_publica(dados.get('temperatura_faixa'))
    listas = {
        'etapas': ('fase', 'amostras', 'graus_hora_acima', 'graus_hora_abaixo'),
        'lacunas': ('inicio', 'fim', 'fase'),
        'trechos_fora_faixa': ('inicio', 'fim', 'lado', 'temp_extrema_c', 'duracao_min'),
        'eventos_porta': ('inicio', 'fim', 'lux_max', 'duracao_min'),
    }
    contagens = {}
    for nome, campos in listas.items():
        fonte = dados.get(nome)
        itens = [item for item in fonte if isinstance(item, dict)] if isinstance(fonte, list) else []
        resultado[nome] = [campos_publicos(item, campos) for item in itens[:500]]
        contagens[nome] = len(itens)
        anteriores = dados.get('detailCounts')
        original = anteriores.get(nome) if isinstance(anteriores, dict) else None
        if type(original) is int and original >= len(itens):
            contagens[nome] = original
    resultado['detailCounts'] = contagens
    return resultado


def documento_publico(dados):
    resultado = campos_publicos(dados, (
        'id', 'fruit', 'producer', 'origin', 'temperature', 'humidity', 'latestAt', 'phase',
        'readingCount', 'readingOffset', 'readingLimit', 'fruta', 'produtor', 'origem', 'selo_faixa_segura',
    ))
    resultado['range'] = faixa_publica(dados.get('range'))
    resultado['seal'] = campos_publicos(dados.get('seal'), ('elegivel', 'motivo', 'titulo'))
    resultado['selo'] = dict(resultado['seal'])
    resultado['monitoring'] = campos_publicos(dados.get('monitoring'), ('state', 'message', 'ageSeconds'))
    if 'analysis' in dados:
        resultado['analysis'] = analise_publica(dados['analysis'])
    if isinstance(dados.get('readings'), list):
        resultado['readings'] = [leitura_publica(item) for item in dados['readings'][:500] if isinstance(item, dict)]
    if isinstance(dados.get('route'), dict):
        fonte = dados['route']
        rota = campos_publicos(fonte, ('available', 'message', 'total', 'offset', 'limit'))
        rota['available'] = fonte.get('available') is True
        itens = fonte.get('items')
        rota['items'] = [campos_publicos(item, ('latitude', 'longitude', 'accuracy', 'measuredAt', 'break'))
                         for item in itens[:500] if isinstance(item, dict)] if rota['available'] and isinstance(itens, list) else []
        if not rota['available']:
            rota['total'] = 0
        resultado['route'] = rota
    return resultado
