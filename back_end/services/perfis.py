"""
Perfil de falha de um lote: aplica, em Python puro, o K-Means treinado em
analytics/perfis_viagem.py.

O semaforo (services/analise.py) diz QUANTO a carga sofreu. O perfil sugere
POR QUE: frio de termostato, falha de refrigeracao, aberturas de porta etc.

O modelo treinado fica em modelos/perfis_centroides.json (versionado): media
e desvio da padronizacao e o centroide padronizado de cada grupo. Aqui so se
padroniza a viagem nova e se escolhe o centroide mais proximo, sem
scikit-learn, numpy ou pandas - a API continua leve.

As 8 features precisam ter a MESMA definicao do script de treino. Por isso
elas sao calculadas com as funcoes de services/analise.py (graus-hora,
trechos fora da faixa e eventos de porta), as mesmas que o script imita.
Se uma definicao mudar aqui, mude no script e retreine o modelo.
"""

import json
import math
import os
import statistics
from functools import lru_cache

from services.analise import (
    calcular_graus_hora,
    detectar_eventos_porta,
    detectar_trechos_fora_da_faixa,
    lado_da_faixa,
    limpar_leituras,
    porta_aberta,
)

CAMINHO_MODELO = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "modelos",
    "perfis_centroides.json",
)

# Evita divisao por zero nas razoes (mesmo valor do script de treino).
EPS = 1e-9

# Fase "Recebido" do lote (TRANSICOES em services/operacao.py: receber 2 -> 3).
# O modelo foi treinado sobre viagens completas: atribuir perfil a uma viagem
# em andamento daria um diagnostico que pode mudar ate o recebimento.
FASE_RECEBIDO = 3


def perfil_liberado(fase):
    """None = chamada sem fase (sem restricao); senao, so na fase Recebido."""
    return fase is None or fase == FASE_RECEBIDO


@lru_cache(maxsize=1)
def carregar_modelo():
    """Le o JSON do modelo uma unica vez por processo."""
    with open(CAMINHO_MODELO, encoding="utf-8") as arquivo:
        return json.load(arquivo)


def features_da_viagem(leituras, faixa):
    """
    Calcula as 7 features de composicao de um lote.

    Devolve um dicionario {nome: valor}. Usa so temperatura e luminosidade,
    que a API recebe; agua livre ficou fora do modelo porque a API nao tem
    esse sensor. Devolve None se houver menos de duas leituras validas: sem
    intervalo de tempo nao ha viagem para descrever.
    """
    leituras = limpar_leituras(leituras)
    if len(leituras) < 2:
        return None

    piso = faixa["temp_min_c"]
    teto = faixa["temp_max_c"]

    acima, abaixo = calcular_graus_hora(leituras, piso, teto)
    total = acima + abaixo

    trechos = detectar_trechos_fora_da_faixa(leituras, piso, teto)
    minutos_fora = sum(trecho["duracao_min"] for trecho in trechos)
    maior_trecho = max((trecho["duracao_min"] for trecho in trechos), default=0.0)

    eventos = detectar_eventos_porta(leituras)
    duracao_h = (leituras[-1]["data_hora"] - leituras[0]["data_hora"]).total_seconds() / 3600

    fora = 0
    fora_com_porta = 0
    for leitura in leituras:
        if lado_da_faixa(leitura["temperatura_c"], piso, teto) is not None:
            fora += 1
            if porta_aberta(leitura["luminosidade_lux"]):
                fora_com_porta += 1

    temperaturas = [leitura["temperatura_c"] for leitura in leituras]

    return {
        "severidade_log": math.log1p(total),
        "fracao_frio": abaixo / (total + EPS),
        "pct_fora_faixa": fora / len(leituras) * 100,
        "concentracao_desvio": maior_trecho / (minutos_fora + EPS),
        "fracao_fora_com_porta": fora_com_porta / (fora + EPS),
        "aberturas_por_dia": len(eventos) / (duracao_h / 24 + EPS),
        "temp_desvio_c": statistics.pstdev(temperaturas),
    }


def padronizar(features, modelo):
    """
    Aplica a padronizacao do treino: (valor - media) / desvio. Feature de
    desvio zero no treino (nunca variou) vira 0, como no StandardScaler.
    """
    padronizadas = []
    for nome, media, desvio in zip(
        modelo["features"], modelo["escala_media"], modelo["escala_desvio"]
    ):
        if desvio == 0:
            padronizadas.append(0.0)
        else:
            padronizadas.append((features[nome] - media) / desvio)
    return padronizadas


def distancia(a, b):
    """Distancia euclidiana entre dois vetores do mesmo tamanho."""
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def perfil_do_lote(leituras, faixa):
    """
    Grupo de falha mais proximo do lote: {"id": int, "rotulo": str, "acao": str}.
    Devolve None quando o lote nao tem desvio relevante (mesmo limiar de
    pct_fora_faixa usado no treino) ou nao tem leituras suficientes.
    """
    features = features_da_viagem(leituras, faixa)
    if features is None:
        return None

    modelo = carregar_modelo()
    if features["pct_fora_faixa"] <= modelo["limiar_desvio_pct"]:
        return None

    ponto = padronizar(features, modelo)
    mais_proximo = min(
        modelo["grupos"],
        key=lambda grupo: distancia(ponto, grupo["centroide_padronizado"]),
    )
    return {
        "id": mais_proximo["id"],
        "rotulo": mais_proximo["rotulo"],
        "acao": mais_proximo.get("acao_sugerida"),
    }
