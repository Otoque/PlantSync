#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
 PLANTSYNC - Perfis de Falha por Viagem (Machine Learning nao supervisionado)
 Projeto Integrador ADS 4o Periodo - Camada de IA, 2a unidade
-------------------------------------------------------------------------------
 Por que este script existe:
   O semaforo do painel (VERDE/AMARELO/LARANJA/VERMELHO) mede QUANTO a carga
   sofreu, pelos graus-hora. Ele nao diz POR QUE. Duas viagens podem receber
   o mesmo AMARELO por causas opostas - compressor degradando, termostato
   desregulado ou porta aberta na doca - e cada causa pede uma acao corretiva
   diferente. Aqui o K-Means agrupa as viagens por PERFIL DE FALHA.

 O que este script faz:
   1. Gera uma base sintetica de viagens (ou le CSVs reais do ThingSpeak).
   2. Calcula 7 features de COMPOSICAO por viagem (natureza do desvio, nao
      tamanho do desvio).
   3. Separa as viagens sem desvio relevante (grupo -1).
   4. Avalia k de 2 a 8 (inercia, silhouette e estabilidade entre sementes)
      e treina o K-Means com o k adotado, justificando a escolha no
      relatorio.
   5. Cruza os grupos com o semaforo e grava graficos, tabela e relatorio em
      analytics/outputs/.
   6. Exporta o modelo treinado para back_end/modelos/perfis_centroides.json,
      que a API usa em Python puro (services/perfis.py).

 Uso:
   python perfis_viagem.py                       # base sintetica, k = 3
   python perfis_viagem.py --viagens 300         # base sintetica maior
   python perfis_viagem.py --k 0                 # k pelo maior silhouette
   python perfis_viagem.py --csv ../data/viagens # uma viagem por CSV
===============================================================================
"""

import argparse
import glob
import json
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")           # backend sem interface grafica
import matplotlib.pyplot as plt
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

# ---------------------------------------------------------------------------
# PARAMETROS DE NEGOCIO
# ATENCAO: estas constantes espelham back_end/services/analise.py e precisam
# ficar em sincronia com ele. Se um limiar mudar la, mude aqui tambem, senao
# o modelo treinado aqui deixa de descrever o que a API calcula.
# ---------------------------------------------------------------------------
LUX_PORTA_ABERTA = 300.0
LIMITE_AMARELO   = 5.0
LIMITE_LARANJA   = 20.0
LIMITE_VERMELHO  = 50.0

# Faixas seguras usadas na base sintetica (piso, teto) em graus C.
FAIXAS = {
    "uva":   (0.0, 4.0),
    "manga": (8.0, 12.0),
}

PASSO_MIN = 5                   # passo de amostragem da base sintetica
EPS = 1e-9                      # evita divisao por zero nas razoes

NIVEIS_SEMAFORO = ["VERDE", "AMARELO", "LARANJA", "VERMELHO"]

# As 7 colunas que ENTRAM no K-Means. A ordem importa: o JSON exportado para
# a API guarda media, desvio e centroides nesta mesma ordem.
#
# agua_livre_max_pct ficou FORA de proposito: a API ainda nao recebe o sensor
# de agua livre. Treinar com uma feature que a inferencia nao tem e
# train/serve skew - o modelo em producao deixaria de ser o que foi avaliado
# aqui (com ela, a API so concordava com o K-Means em 91% das viagens). Ela
# continua nas colunas descritivas, para leitura humana dos grupos.
FEATURES = [
    "severidade_log",
    "fracao_frio",
    "pct_fora_faixa",
    "concentracao_desvio",
    "fracao_fora_com_porta",
    "aberturas_por_dia",
    "temp_desvio_c",
]

# Rotulo do perfil "misto": a secao de estabilidade compara por este texto.
# Os rotulos e acoes sao lidos pelo usuario no painel e no laudo, por isso
# levam acentos; comentarios e docstrings continuam sem.
PERFIL_MISTO = "Desvio misto (calor e frio na mesma viagem)"

# Sementes do teste de estabilidade: o modelo e retreinado em uma base nova
# para cada uma, e o perfil so e aceito se aparecer em todas.
SEMENTES_ESTABILIDADE = [1, 2, 3, 7, 11, 21]

# Colunas descritivas: vao para a tabela e o relatorio, NUNCA para o treino.
DESCRITIVAS = [
    "agua_livre_max_pct",
    "graus_hora_acima",
    "graus_hora_abaixo",
    "maior_trecho_fora_min",
    "minutos_fora_total",
    "n_eventos_porta",
    "minutos_porta_total",
    "duracao_h",
]

PASTA_BASE = os.path.dirname(os.path.abspath(__file__))
PASTA_SAIDA = os.path.join(PASTA_BASE, "outputs")
CAMINHO_MODELO = os.path.join(PASTA_BASE, "..", "back_end", "modelos",
                              "perfis_centroides.json")

# Paleta categorica (ordem fixa por id de grupo) e cinza para as excluidas.
CORES_GRUPO = ["#257de0", "#f47230", "#00b894", "#f2a600",
               "#ee7fac", "#008a17", "#8a5cd6", "#c0392b"]
MARCADORES_GRUPO = ["o", "s", "^", "D", "v", "P", "X", "*"]
COR_NEUTRA = "#9CA3AF"
COR_TEXTO = "#374151"


# ===========================================================================
# 1. GERACAO SINTETICA
# ===========================================================================
# DECISAO DE PROJETO: o gerador NAO tem modos de falha discretos. Cada evento
# (calor, frio, porta) tem probabilidade propria e parametros sorteados de
# forma CONTINUA (inicio, duracao, intensidade, quantidade), e os eventos se
# sobrepoem livremente na mesma viagem. Se o gerador tivesse 4 modos fechados
# e o K-Means achasse 4 grupos, o resultado seria so o eco do gerador e nao
# provaria nada sobre a tecnica. Aqui os grupos precisam emergir de uma
# mistura continua - inclusive viagens com mais de uma causa ao mesmo tempo.
def simular_viagem(rng, fruta):
    """Simula uma viagem de 48 a 96 h, passo de 5 min, para a fruta dada."""
    piso, teto = FAIXAS[fruta]
    duracao_h = rng.uniform(48, 96)
    n = int(duracao_h * 60 / PASSO_MIN) + 1
    h = np.arange(n) * PASSO_MIN / 60.0

    # --- Temperatura base: setpoint perto do meio da faixa, ondulacao do
    #     ciclo do compressor e ruido do sensor.
    setpoint = (piso + teto) / 2 + rng.normal(0, 0.35)
    amplitude = rng.uniform(0.2, 0.6)
    temp = (setpoint
            + amplitude * np.sin(2 * np.pi * h / rng.uniform(1.0, 2.0))
            + rng.normal(0, 0.15, n))

    # --- a) Falha de refrigeracao (calor): episodio unico prolongado.
    #     Rampa de subida, patamar e recuperacao, tudo com tempos continuos.
    if rng.random() < 0.45:
        inicio = rng.uniform(0.05, 0.75) * duracao_h
        dur = rng.lognormal(np.log(6.0), 0.6)          # horas, cauda longa
        pico = rng.uniform(2.5, 9.0)                   # graus acima do setpoint
        subida = max(0.5, dur * rng.uniform(0.2, 0.5))
        recup = rng.uniform(1.0, 4.0)
        t = h - inicio
        perfil = np.where(t < 0, 0.0,
                 np.where(t < subida, t / subida,
                 np.where(t < dur, 1.0,
                 np.clip(1 - (t - dur) / recup, 0, 1))))
        temp += pico * perfil

    # --- b) Termostato desregulado (frio): queda continua a partir de um
    #     instante, com taxa sorteada; pode ou nao ser corrigida depois.
    if rng.random() < 0.28:
        inicio = rng.uniform(0.0, 0.7) * duracao_h
        taxa = rng.uniform(0.05, 0.35)                 # graus por hora
        queda_max = rng.uniform(2.5, 7.0)
        t = np.clip(h - inicio, 0, None)
        queda = np.minimum(taxa * t, queda_max)
        if rng.random() < 0.4:                         # alguem corrigiu
            fim = inicio + rng.uniform(6, 30)
            queda = np.where(h > fim,
                             queda * np.exp(-(h - fim) / 1.5), queda)
        temp -= queda

    # --- c) Aberturas de porta: quantidade por Poisson com taxa sorteada.
    #     Cada abertura acende a luz acima de 300 lux e empurra a temperatura
    #     por poucos minutos (pulso que decai depois que a porta fecha).
    luz = np.abs(rng.normal(4, 2, n))
    taxa_aberturas = rng.gamma(shape=0.8, scale=4.0)   # media ~3 por viagem
    n_aberturas = rng.poisson(taxa_aberturas)
    for _ in range(n_aberturas):
        inicio = rng.uniform(0, duracao_h)
        dur_min = rng.uniform(5, 30)
        aberta = (h >= inicio) & (h <= inicio + dur_min / 60.0)
        luz[aberta] = rng.uniform(420, 900, aberta.sum())
        empurrao = rng.uniform(2.0, 6.0)
        t = h - inicio
        pulso = np.where(t < 0, 0.0,
                np.where(t <= dur_min / 60.0,
                         np.clip(t / (dur_min / 60.0 * 0.5), 0, 1),
                         np.exp(-(t - dur_min / 60.0) / 0.25)))
        temp += empurrao * pulso

    # --- Umidade: anticorrelacionada com a temperatura.
    umidade = np.clip(91.0 - (temp - setpoint) * 2.2 + rng.normal(0, 0.9, n),
                      40, 100)

    # --- Agua livre: acumulador com escoamento. Sobe com a condensacao do
    #     calor acima do teto e com o ar umido que entra a cada abertura, e
    #     drena com constante de tempo de algumas horas. Uma soma sem
    #     escoamento saturava em 100% nas viagens graves e virava so mais uma
    #     medida de gravidade - o que as features de composicao evitam.
    excesso = np.clip(temp - teto, 0, None)
    aberta = luz > LUX_PORTA_ABERTA
    dt_h = PASSO_MIN / 60.0
    tau_h = rng.uniform(4.0, 10.0)
    base_agua = 35.0 + rng.normal(0, 2.0)
    agua = np.empty(n)
    nivel = base_agua
    for i in range(n):
        entrada = 1.2 * excesso[i] + (25.0 if aberta[i] else 0.0)
        nivel += (entrada - (nivel - base_agua) / tau_h) * dt_h
        agua[i] = nivel
    agua = np.clip(agua + rng.normal(0, 1.5, n), 0, 100)

    return pd.DataFrame({
        "horas": h,
        "temperatura_c": np.round(temp, 2),
        "umidade_ar_pct": np.round(umidade, 2),
        "luminosidade_lux": np.round(luz, 0),
        "agua_livre_pct": np.round(agua, 2),
    })


def gerar_base_sintetica(n_viagens, semente):
    rng = np.random.default_rng(semente)
    viagens = []
    for i in range(n_viagens):
        fruta = "uva" if rng.random() < 0.55 else "manga"
        viagens.append((f"V{i + 1:03d}", fruta, simular_viagem(rng, fruta)))
    return viagens


def carregar_pasta_csv(pasta):
    """
    Uma viagem por CSV exportado do ThingSpeak. A fruta vem do nome do
    arquivo ("manga" no nome = manga; qualquer outro = uva).
    """
    # O normalizar() do pipeline exploratorio ja traduz field1..field7.
    from eda_plantsync import normalizar

    arquivos = sorted(glob.glob(os.path.join(pasta, "*.csv")))
    if not arquivos:
        sys.exit(f"[ERRO] Nenhum CSV em: {pasta}")
    viagens = []
    for caminho in arquivos:
        nome = os.path.splitext(os.path.basename(caminho))[0]
        fruta = "manga" if "manga" in nome.lower() else "uva"
        df = normalizar(pd.read_csv(caminho))
        df = df.drop_duplicates(subset=["created_at"]).dropna(subset=["created_at"])
        df = df[(df["temperatura_c"] >= -40) & (df["temperatura_c"] <= 80)]
        if len(df) < 2:
            print(f"[AVISO] {nome}: menos de 2 leituras validas, ignorada.")
            continue
        df["horas"] = (df["created_at"] - df["created_at"].iloc[0]).dt.total_seconds() / 3600
        viagens.append((nome, fruta, df.reset_index(drop=True)))
    print(f"[INFO ] {len(viagens)} viagem(ns) carregada(s) de {pasta}")
    return viagens


# ===========================================================================
# 2. FEATURES DE COMPOSICAO
# ===========================================================================
# DECISAO CRITICA: as features descrevem a NATUREZA do desvio, nao o tamanho.
# Grandezas brutas (graus-hora, minutos fora, numero de aberturas) crescem
# todas juntas com a GRAVIDADE; com elas o K-Means acha k=2 e separa so
# "leve x grave", que e exatamente o que o semaforo ja faz. A unica medida de
# tamanho que entra e severidade_log, comprimida por log1p para nao dominar.
#
# As definicoes abaixo seguem services/analise.py e services/perfis.py da API:
#   - graus-hora pela media das duas pontas de cada intervalo, calor e frio
#     separados (nao se compensam);
#   - trecho fora da faixa = leituras seguidas do mesmo lado, duracao do
#     primeiro ao ultimo horario do trecho;
#   - evento de porta = leituras seguidas com luz > 300 lux.
def _trechos(mascara_ou_lado, horas):
    """Duracoes (min) dos trechos de valores iguais e nao nulos seguidos."""
    duracoes = []
    inicio = None
    atual = 0
    for i, valor in enumerate(mascara_ou_lado):
        if valor != atual:
            if atual != 0:
                duracoes.append((horas[i - 1] - horas[inicio]) * 60)
            inicio = i if valor != 0 else None
            atual = valor
    if atual != 0:
        duracoes.append((horas[len(horas) - 1] - horas[inicio]) * 60)
    return duracoes


def features_da_viagem(df, fruta):
    piso, teto = FAIXAS[fruta]
    horas = df["horas"].to_numpy(dtype=float)
    temp = df["temperatura_c"].to_numpy(dtype=float)
    luz = df["luminosidade_lux"].fillna(0).to_numpy(dtype=float)

    # Graus-hora nos dois lados, separados.
    dt = np.diff(horas)
    calor = np.clip(temp - teto, 0, None)
    frio = np.clip(piso - temp, 0, None)
    gh_acima = float(np.sum((calor[:-1] + calor[1:]) / 2 * dt))
    gh_abaixo = float(np.sum((frio[:-1] + frio[1:]) / 2 * dt))
    gh_total = gh_acima + gh_abaixo

    # Lado de cada leitura: +1 calor, -1 frio, 0 dentro da faixa.
    lado = np.where(temp > teto, 1, np.where(temp < piso, -1, 0))
    fora = lado != 0
    porta = luz > LUX_PORTA_ABERTA

    trechos_fora = _trechos(lado, horas)
    eventos_porta = _trechos(porta.astype(int), horas)
    minutos_fora = float(sum(trechos_fora))
    maior_trecho = float(max(trechos_fora)) if trechos_fora else 0.0
    duracao_h = float(horas[-1] - horas[0])

    if "agua_livre_pct" in df and df["agua_livre_pct"].notna().any():
        agua_max = float(df["agua_livre_pct"].max())
    else:
        agua_max = np.nan

    return {
        # --- features do modelo ---
        "severidade_log": float(np.log1p(gh_total)),
        "fracao_frio": gh_abaixo / (gh_total + EPS),
        "pct_fora_faixa": float(fora.mean() * 100),
        "concentracao_desvio": maior_trecho / (minutos_fora + EPS),
        "fracao_fora_com_porta": float((fora & porta).sum() / (fora.sum() + EPS)),
        "aberturas_por_dia": len(eventos_porta) / (duracao_h / 24 + EPS),
        "temp_desvio_c": float(np.std(temp)),
        # --- descritivas ---
        "agua_livre_max_pct": agua_max,
        "graus_hora_acima": gh_acima,
        "graus_hora_abaixo": gh_abaixo,
        "maior_trecho_fora_min": maior_trecho,
        "minutos_fora_total": minutos_fora,
        "n_eventos_porta": len(eventos_porta),
        "minutos_porta_total": float(sum(eventos_porta)),
        "duracao_h": duracao_h,
    }


def classificar_risco(graus_hora):
    """Mesmo criterio de services/analise.py."""
    if graus_hora < LIMITE_AMARELO:
        return "VERDE"
    if graus_hora < LIMITE_LARANJA:
        return "AMARELO"
    if graus_hora < LIMITE_VERMELHO:
        return "LARANJA"
    return "VERMELHO"


def montar_tabela(viagens):
    linhas = []
    for viagem_id, fruta, df in viagens:
        feats = features_da_viagem(df, fruta)
        # O semaforo da API pega o pior lado: calor e frio nao se compensam.
        feats["nivel_semaforo"] = classificar_risco(
            max(feats["graus_hora_acima"], feats["graus_hora_abaixo"]))
        linhas.append({"viagem": viagem_id, "fruta": fruta, **feats})
    # Sem sensor de agua livre a coluna fica vazia (NaN): ela e so descritiva.
    return pd.DataFrame(linhas)


# ===========================================================================
# 3. MODELO
# ===========================================================================
def criar_modelo(k):
    # A padronizacao e OBRIGATORIA: o K-Means mede distancia euclidiana, e
    # features em escalas diferentes (pct_fora_faixa vai a 100, fracao_frio
    # fica entre 0 e 1) fariam a de maior amplitude dominar a conta sozinha.
    # Com o StandardScaler cada feature passa a ter media 0 e desvio 1.
    return Pipeline([
        ("escala", StandardScaler()),
        ("kmeans", KMeans(n_clusters=k, n_init=50, random_state=42)),
    ])


def avaliar_k(X, k_min=2, k_max=8):
    resultados = []
    for k in range(k_min, min(k_max, len(X) - 1) + 1):
        modelo = criar_modelo(k).fit(X)
        Xp = modelo.named_steps["escala"].transform(X)
        rotulos = modelo.named_steps["kmeans"].labels_
        resultados.append({
            "k": k,
            "inercia": float(modelo.named_steps["kmeans"].inertia_),
            "silhouette": float(silhouette_score(Xp, rotulos)),
        })
    return pd.DataFrame(resultados)


# ===========================================================================
# 4. INTERPRETACAO DOS GRUPOS
# ===========================================================================
def leitura_sugerida(c):
    """
    Regra simples sobre o centroide (em unidades originais) para sugerir uma
    leitura operacional. E so ponto de partida: a interpretacao final e da
    equipe, olhando os centroides e as viagens de cada grupo.
    """
    if c["fracao_frio"] >= 0.5:
        return ("Termostato desregulado (frio)",
                "Revisar setpoint e calibração do termostato do baú.")
    if c["fracao_frio"] >= 0.1:
        return (PERFIL_MISTO,
                "Revisar o controle de temperatura como um todo: compressor, "
                "termostato e manuseio.")
    if c["fracao_fora_com_porta"] >= 0.35 and c["concentracao_desvio"] < 0.6:
        return ("Manuseio / aberturas de porta",
                "Reduzir tempo de doca e número de aberturas; treinar equipe.")
    if c["concentracao_desvio"] >= 0.6:
        return ("Falha de refrigeração (episódio único)",
                "Manutenção do compressor e do sistema de refrigeração.")
    return ("Desvio intermitente / misto",
            "Investigar causas combinadas: vedação, ciclagem e manuseio.")


def interpretar_grupos(centroides_orig):
    """Leitura de cada grupo, garantindo rotulos distintos quando repetem."""
    leituras = {g: leitura_sugerida(c) for g, c in centroides_orig.iterrows()}
    contagem = {}
    for rotulo, _ in leituras.values():
        contagem[rotulo] = contagem.get(rotulo, 0) + 1
    # Se dois grupos caem na mesma regra, diferencia pela severidade.
    for rotulo, qtd in contagem.items():
        if qtd > 1:
            grupos = [g for g, (r, _) in leituras.items() if r == rotulo]
            grupos.sort(key=lambda g: centroides_orig.loc[g, "severidade_log"])
            for i, g in enumerate(grupos):
                sufixo = "mais leve" if i == 0 else ("mais grave" if i == len(grupos) - 1
                                                     else f"intermediário {i}")
                leituras[g] = (f"{rotulo} - {sufixo}", leituras[g][1])
    return leituras


def testar_estabilidade(n_viagens, limiar, k_min=2, k_max=8):
    """
    Retreina o modelo em uma base sintetica NOVA para cada semente e, para
    cada k, registra a leitura sugerida de cada grupo.

    Uma particao com k grupos so se sustenta numa semente se der k leituras
    DIFERENTES: dois grupos com a mesma leitura sao um corte por gravidade de
    um perfil que ja existe, nao um perfil novo. Devolve
    {semente: {k: [grupos ordenados pela leitura]}}, cada grupo com a
    leitura e os valores do centroide que a decidiram.
    """
    resultado = {}
    for semente in SEMENTES_ESTABILIDADE:
        tabela = montar_tabela(gerar_base_sintetica(n_viagens, semente))
        X = tabela.loc[tabela["pct_fora_faixa"] > limiar, FEATURES].to_numpy()
        resultado[semente] = {}
        for k in range(k_min, k_max + 1):
            modelo = criar_modelo(k).fit(X)
            centros = modelo.named_steps["escala"].inverse_transform(
                modelo.named_steps["kmeans"].cluster_centers_)
            grupos = []
            for c in centros:
                c = pd.Series(c, index=FEATURES)
                grupos.append({
                    "leitura": leitura_sugerida(c)[0],
                    "fracao_frio": float(c["fracao_frio"]),
                    "concentracao_desvio": float(c["concentracao_desvio"]),
                    "fracao_fora_com_porta": float(c["fracao_fora_com_porta"]),
                })
            resultado[semente][k] = sorted(grupos, key=lambda g: g["leitura"])
    return resultado


def leituras_de(grupos):
    return [g["leitura"] for g in grupos]


def sustenta(grupos):
    """A particao se sustenta se cada grupo tem uma leitura diferente."""
    return len(set(leituras_de(grupos))) == len(grupos)


def k_estaveis(estabilidade):
    """k cujas particoes se sustentam em TODAS as sementes."""
    ks = next(iter(estabilidade.values())).keys()
    return [k for k in ks
            if all(sustenta(por_k[k]) for por_k in estabilidade.values())]


# ===========================================================================
# 5. VISUALIZACAO
# ===========================================================================
def _estilo_eixo(ax):
    ax.grid(alpha=0.25)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(colors=COR_TEXTO)


def grafico_escolha_k(avaliacao, k_adotado, k_max_sil):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.8))
    fig.suptitle("PlantSync - Escolha do número de grupos (k)",
                 fontsize=14, fontweight="bold")

    for ax, coluna, titulo in [(ax1, "inercia", "Cotovelo (inércia)"),
                               (ax2, "silhouette", "Silhouette médio")]:
        ax.plot(avaliacao["k"], avaliacao[coluna], color="#257de0", lw=2,
                marker="o", ms=8, mec="white", mew=2)
        ax.axvline(k_adotado, color="#0B6E4F", lw=2,
                   label=f"k adotado = {k_adotado}")
        if k_max_sil != k_adotado:
            ax.axvline(k_max_sil, color="#991B1B", lw=1.5, ls="--",
                       label=f"maior silhouette (k = {k_max_sil})")
        ax.set_title(titulo, fontweight="bold")
        ax.set_xlabel("k (número de grupos)")
        ax.set_xticks(avaliacao["k"])
        ax.legend(fontsize=9, framealpha=0.9)
        _estilo_eixo(ax)

    for _, linha in avaliacao.iterrows():
        ax2.annotate(f"{linha['silhouette']:.3f}", (linha["k"], linha["silhouette"]),
                     textcoords="offset points", xytext=(0, 9), ha="center",
                     fontsize=8, color=COR_TEXTO)
    ax2.margins(y=0.18)          # folga para os rotulos nao tocarem a linha
    ax1.set_ylabel("Inércia (soma das distâncias ao quadrado)")
    ax2.set_ylabel("Silhouette (-1 a 1)")

    plt.tight_layout()
    caminho = os.path.join(PASTA_SAIDA, "03_escolha_k.png")
    fig.savefig(caminho, dpi=140)
    plt.close(fig)
    print(f"[SAIDA] Grafico salvo: {caminho}")


def grafico_clusters(tabela, Xp, grupos_treino, rotulos):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 6.2),
                                   gridspec_kw={"width_ratios": [1.1, 1]})
    fig.suptitle("PlantSync - Perfis de falha (K-Means) x semáforo de risco",
                 fontsize=14, fontweight="bold")

    # --- (esq) PCA 2D: so para DESENHAR. O K-Means rodou nas features do modelo.
    pca = PCA(n_components=2, random_state=42)
    P = pca.fit_transform(Xp)
    for g in sorted(rotulos):
        m = grupos_treino == g
        ax1.scatter(P[m, 0], P[m, 1], s=55, color=CORES_GRUPO[g],
                    marker=MARCADORES_GRUPO[g], edgecolor="white", lw=1.2,
                    label=f"G{g}: {rotulos[g]} ({m.sum()})")
    var = pca.explained_variance_ratio_ * 100
    ax1.set_title("Viagens no plano PCA (apenas visualização;\n"
                  f"o agrupamento usa as {len(FEATURES)} features)", fontweight="bold")
    ax1.set_xlabel(f"Componente 1 ({var[0]:.1f}% da variância)")
    ax1.set_ylabel(f"Componente 2 ({var[1]:.1f}% da variância)")
    ax1.legend(fontsize=8, loc="best", framealpha=0.9)
    _estilo_eixo(ax1)

    # --- (dir) barras empilhadas: nivel do semaforo x grupo.
    cruz = pd.crosstab(tabela["nivel_semaforo"], tabela["grupo"]) \
             .reindex(index=NIVEIS_SEMAFORO, fill_value=0)
    base = np.zeros(len(cruz))
    colunas = [g for g in sorted(cruz.columns) if g >= 0] + \
              ([-1] if -1 in cruz.columns else [])
    for g in colunas:
        valores = cruz[g].to_numpy()
        cor = COR_NEUTRA if g == -1 else CORES_GRUPO[g]
        nome = "Sem desvio relevante" if g == -1 else f"G{g}: {rotulos[g]}"
        ax2.bar(cruz.index, valores, bottom=base, color=cor, label=nome,
                edgecolor="white", linewidth=2, width=0.6)
        for i, v in enumerate(valores):
            if v >= 3:
                ax2.text(i, base[i] + v / 2, str(v), ha="center", va="center",
                         fontsize=9, color="white", fontweight="bold")
        base += valores
    for i, total in enumerate(base):
        ax2.text(i, total + 0.8, f"{int(total)}", ha="center", fontsize=9,
                 color=COR_TEXTO)
    ax2.set_title("Composição de cada nível do semáforo por perfil",
                  fontweight="bold")
    ax2.set_xlabel("Nível do semáforo (graus-hora)")
    ax2.set_ylabel("Número de viagens")
    ax2.legend(fontsize=8, loc="upper right", framealpha=0.9)
    _estilo_eixo(ax2)

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    caminho = os.path.join(PASTA_SAIDA, "04_clusters.png")
    fig.savefig(caminho, dpi=140)
    plt.close(fig)
    print(f"[SAIDA] Grafico salvo: {caminho}")
    return cruz


# ===========================================================================
# 6. EXPORTACAO DO MODELO PARA A API
# ===========================================================================
def exportar_modelo(modelo, centroides_orig, leituras, limiar, n_treino):
    """
    Grava o modelo treinado em JSON para a API usar SEM scikit-learn: media e
    desvio do StandardScaler (para padronizar uma viagem nova) e, por grupo,
    o centroide padronizado (onde a distancia e medida) e o original (para
    leitura humana). Este arquivo e versionado no git.
    """
    escala = modelo.named_steps["escala"]
    kmeans = modelo.named_steps["kmeans"]
    grupos = []
    for g, centro in enumerate(kmeans.cluster_centers_):
        grupos.append({
            "id": g,
            "rotulo": leituras[g][0],
            "acao_sugerida": leituras[g][1],
            "centroide_padronizado": [round(float(v), 6) for v in centro],
            "centroide": {f: round(float(centroides_orig.loc[g, f]), 4)
                          for f in FEATURES},
        })
    conteudo = {
        "descricao": "Perfis de falha por viagem (K-Means). Gerado por "
                     "analytics/perfis_viagem.py - nao editar a mao, exceto rotulos.",
        "gerado_em": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "k": int(kmeans.n_clusters),
        "viagens_no_treino": int(n_treino),
        "limiar_desvio_pct": limiar,
        "lux_porta_aberta": LUX_PORTA_ABERTA,
        "features": FEATURES,
        "escala_media": [round(float(v), 6) for v in escala.mean_],
        "escala_desvio": [round(float(v), 6) for v in escala.scale_],
        "grupos": grupos,
    }
    os.makedirs(os.path.dirname(CAMINHO_MODELO), exist_ok=True)
    with open(CAMINHO_MODELO, "w", encoding="utf-8") as f:
        json.dump(conteudo, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[SAIDA] Modelo para a API: {os.path.normpath(CAMINHO_MODELO)}")


# ===========================================================================
# 7. RELATORIO
# ===========================================================================
def emitir_relatorio(tabela, avaliacao, k, k_max_sil, centroides_pad,
                     centroides_orig, leituras, cruz, args, fonte, estabilidade):
    linhas = []
    add = linhas.append
    treino = tabela[tabela["grupo"] >= 0]
    excluidas = tabela[tabela["grupo"] == -1]

    add("=" * 78)
    add(" PLANTSYNC - RELATORIO DE PERFIS DE FALHA POR VIAGEM (K-MEANS)")
    add(" Projeto Integrador ADS 4o Periodo - Camada de IA, 2a unidade")
    add(f" Gerado em: {datetime.now():%d/%m/%Y %H:%M:%S}")
    add("=" * 78)

    add("")
    add("1. BASE ANALISADA")
    add("-" * 78)
    add(f"  Fonte...............................: {fonte}")
    add(f"  Viagens analisadas..................: {len(tabela)} "
        f"(uva {int((tabela['fruta'] == 'uva').sum())}, "
        f"manga {int((tabela['fruta'] == 'manga').sum())})")
    add(f"  Limiar de desvio relevante..........: pct_fora_faixa > {args.limiar_desvio}%")
    add(f"  Viagens no agrupamento..............: {len(treino)}")
    add(f"  Viagens sem desvio (grupo -1).......: {len(excluidas)}")
    add("     ^ viagem sem desvio nao tem perfil de falha a classificar; mante-las")
    add("       cria um grupo denso que puxa o modelo para 'tranquila x ruim'.")
    add(f"  Features do modelo ({len(FEATURES)})..............: {', '.join(FEATURES)}")
    add("     ^ features de COMPOSICAO (natureza do desvio). Grandezas brutas")
    add("       crescem juntas com a gravidade e reduziriam o modelo ao semaforo.")
    add("     ^ agua livre NAO entra: a API nao recebe esse sensor, e treinar com")
    add("       ela seria train/serve skew. Fica so nas colunas descritivas.")

    add("")
    add("2. ESCOLHA DE k")
    add("-" * 78)
    add("   k     inercia   silhouette")
    for _, r in avaliacao.iterrows():
        marca = []
        if r["k"] == k:
            marca.append("<- adotado")
        if r["k"] == k_max_sil:
            marca.append("<- maior silhouette")
        add(f"  {int(r['k']):>2}  {r['inercia']:>10.1f}   {r['silhouette']:>9.4f}  "
            f"{' '.join(marca)}")
    sil_k = float(avaliacao.loc[avaliacao["k"] == k, "silhouette"].iloc[0])
    sil_max = float(avaliacao["silhouette"].max())
    perda = (sil_max - sil_k) / sil_max * 100 if sil_max > 0 else 0.0
    estaveis = k_estaveis(estabilidade) if estabilidade else None
    sil = dict(zip(avaliacao["k"].astype(int), avaliacao["silhouette"]))
    add("")
    add("  Justificativa:")
    if k == k_max_sil:
        add(f"  O k adotado ({k}) coincide com o maior silhouette ({sil_max:.4f}).")
    else:
        add(f"  O maior silhouette ocorre em k={k_max_sil} ({sil_max:.4f}), mas adotou-se")
        add(f"  k={k} ({sil_k:.4f}), {perda:.1f}% abaixo do maximo.")
    if estaveis is None:
        add("  Sem teste de estabilidade (dados reais): confira a secao 7 antes de")
        add("  usar estes grupos.")
    elif k not in estaveis:
        add(f"  ATENCAO: k={k} NAO e estavel sob variacao da semente (secao 3).")
    else:
        if estaveis == [k]:
            add(f"  Motivo: k={k} e a UNICA configuracao estavel sob variacao da")
            add("  semente (secao 3).")
        else:
            lista = ", ".join(str(x) for x in estaveis)
            melhor = max(estaveis, key=lambda x: sil.get(x, -1))
            add(f"  Motivo: so k = {lista} sao estaveis sob variacao da semente (secao 3).")
            if melhor == k:
                add(f"  Entre eles, k={k} tem o maior silhouette ({sil_k:.4f}).")
            else:
                add(f"  ATENCAO: entre eles, k={melhor} tem silhouette maior que k={k}.")
        for outro in sorted(sil):
            if outro == k or outro in estaveis:
                continue
            if outro == k_max_sil or outro == k + 1:
                n_ok = sum(sustenta(por_k[outro]) for por_k in estabilidade.values())
                add(f"  k={outro} nao se sustenta: so da perfis distintos em {n_ok} de "
                    f"{len(estabilidade)} sementes;")
                add("  nas demais, o grupo extra repete um perfil (corte por gravidade).")
        for menor in [x for x in estaveis if x < k]:
            if all(PERFIL_MISTO in leituras_de(por_k[menor])
                   for por_k in estabilidade.values()):
                add(f"  k={menor} e estavel, mas em todas as sementes um dos grupos junta")
                add("  viagens de calor e de frio (leitura 'misto', centroide com")
                add("  fracao_frio intermediaria): causas com acoes opostas no mesmo grupo.")
    add("  O escopo da disciplina proibe escolher a configuracao apenas pela")
    add("  maior metrica; a escolha pesou estabilidade e interpretabilidade.")

    add("")
    add("3. ESTABILIDADE SOB VARIACAO DA SEMENTE (validacao)")
    add("-" * 78)
    if not estabilidade:
        add("  Nao se aplica: com dados reais nao ha semente para variar.")
    else:
        sementes = list(estabilidade)
        add(f"  Sementes testadas: {', '.join(str(s) for s in sementes)}.")
        add(f"  Para cada semente, uma base sintetica NOVA de {args.viagens} viagens")
        add("  e gerada, o modelo e retreinado e cada grupo recebe a leitura")
        add("  sugerida pela regra da secao 6. Uma particao se sustenta quando")
        add("  da k leituras diferentes; leitura repetida e corte por gravidade.")
        add("")
        add("   k   silhouette*  particoes que se sustentam")
        for kk in estabilidade[sementes[0]]:
            n_ok = sum(sustenta(por_k[kk]) for por_k in estabilidade.values())
            marca = "<- adotado" if kk == k else ""
            add(f"  {kk:>2}   {sil.get(kk, float('nan')):>10.4f}   "
                f"{n_ok} de {len(sementes)} sementes   {marca}")
        add("  * silhouette da base principal (secao 2).")
        for kk in (k, k + 1):
            if kk not in estabilidade[sementes[0]]:
                continue
            add("")
            add(f"  Grupos com k={kk} (valores do centroide):")
            for s in sementes:
                grupos = estabilidade[s][kk]
                situacao = "ok" if sustenta(grupos) else "REPETE PERFIL"
                add(f"    semente {s:>2} [{situacao}]")
                for g in grupos:
                    add(f"      {g['leitura']:<44} frio {g['fracao_frio']:.2f}  "
                        f"conc {g['concentracao_desvio']:.2f}  "
                        f"porta {g['fracao_fora_com_porta']:.2f}")

        # Presenca de cada perfil com o k adotado.
        presenca = {}
        for s in sementes:
            for leitura in set(leituras_de(estabilidade[s][k])):
                presenca.setdefault(leitura, []).append(s)
        add("")
        add(f"  Presenca de cada perfil com k={k}:")
        for leitura, onde in sorted(presenca.items(), key=lambda x: (-len(x[1]), x[0])):
            add(f"    {leitura:<44} {len(onde)} de {len(sementes)} sementes")
        frequentes = {l for l, onde in presenca.items() if len(onde) > len(sementes) / 2}
        for s in sementes:
            grupos = estabilidade[s][k]
            faltam = frequentes - set(leituras_de(grupos))
            extras = [g for g in grupos if g["leitura"] not in frequentes]
            if faltam and extras:
                g = extras[0]
                add(f"    semente {s}: no lugar de '{', '.join(sorted(faltam))}'")
                add(f"      a regra leu '{g['leitura']}'")
                add(f"      (centroide: frio {g['fracao_frio']:.2f}, "
                    f"conc {g['concentracao_desvio']:.2f}). Um grupo perto de um")
                add("      limiar da regra pode mudar de leitura sem que o agrupamento")
                add("      em si tenha mudado.")

    add("")
    add("4. CENTROIDES NAS FEATURES DO MODELO (padronizadas, media 0 desvio 1)")
    add("-" * 78)
    add(centroides_pad.round(2).to_string())

    add("")
    add("5. CENTROIDES NAS GRANDEZAS ORIGINAIS (media de cada grupo)")
    add("-" * 78)
    add(centroides_orig[FEATURES].round(2).to_string())
    add("")
    add("  Descritivas (nao entram no modelo):")
    add(treino.groupby("grupo")[DESCRITIVAS].mean().round(1).to_string())

    add("")
    add("6. INTERPRETACAO DOS GRUPOS")
    add("-" * 78)
    add("  Leitura sugerida por regra sobre os centroides:")
    add("    fracao_frio >= 0.5                                  -> frio")
    add("    0.1 <= fracao_frio < 0.5                            -> misto")
    add("    fracao_fora_com_porta >= 0.35 e concentracao < 0.6  -> manuseio")
    add("    concentracao_desvio >= 0.6                          -> episodio unico")
    add("    caso contrario                                      -> intermitente")
    for g in range(k):
        c = centroides_orig.loc[g]
        n = int((tabela["grupo"] == g).sum())
        add("")
        add(f"  G{g} - {leituras[g][0]}  ({n} viagens)")
        add(f"     frio {c['fracao_frio']:.2f} | concentracao {c['concentracao_desvio']:.2f} | "
            f"fora c/ porta {c['fracao_fora_com_porta']:.2f} | "
            f"aberturas/dia {c['aberturas_por_dia']:.1f} | "
            f"fora {c['pct_fora_faixa']:.1f}%")
        add(f"     Acao sugerida: {leituras[g][1]}")
    add("")
    add("  AVISO: a regra so sugere. A interpretacao final de cada grupo e da")
    add("  equipe, conferindo os centroides e algumas viagens de cada grupo.")

    add("")
    add("7. CRUZAMENTO SEMAFORO x GRUPO  (resultado central)")
    add("-" * 78)
    tab = cruz.copy()
    tab.columns = ["sem desvio" if c == -1 else f"G{c}" for c in tab.columns]
    add(tab.to_string())
    so_grupos = cruz[[c for c in cruz.columns if c >= 0]]
    divididos = []
    for nivel, linha in so_grupos.iterrows():
        perfis = int((linha > 0).sum())
        total = int(linha.sum())
        if total == 0:
            add(f"  {nivel:<9}: nenhuma viagem no agrupamento")
            continue
        partes = ", ".join(f"G{g} {v / total * 100:.0f}%" for g, v in linha.items() if v > 0)
        add(f"  {nivel:<9}: {total:>3} viagens em {perfis} perfil(is) -> {partes}")
        if perfis > 1:
            divididos.append(nivel)
    add("")
    add(f"  Niveis do semaforo com mais de um perfil: {len(divididos)} de "
        f"{int((so_grupos.sum(axis=1) > 0).sum())} ({', '.join(divididos) or 'nenhum'})")
    if len(divididos) >= 2:
        add("  O cruzamento NAO e diagonal: o mesmo nivel de risco reune viagens com")
        add("  causas diferentes. O agrupamento acrescenta informacao ao semaforo.")
    else:
        add("  ATENCAO: o cruzamento esta proximo de diagonal - os grupos estao")
        add("  repetindo o semaforo e o agrupamento seria redundante.")

    add("")
    add("8. APLICACAO NO PLANTSYNC")
    add("-" * 78)
    add("  - O modelo treinado vai para back_end/modelos/perfis_centroides.json")
    add("    (media e desvio da padronizacao + centroides de cada grupo).")
    add(f"  - A API (services/perfis.py) recalcula as mesmas {len(FEATURES)} features de um lote")
    add("    em Python puro, padroniza com a media e o desvio do JSON e atribui o")
    add("    grupo do centroide mais proximo (distancia euclidiana).")
    add("  - analisar_lote() devolve perfil_id e perfil_rotulo ao lado do nivel do")
    add("    semaforo: o nivel diz QUANTO, o perfil sugere POR QUE e qual acao")
    add("    corretiva priorizar (manutencao, termostato ou manuseio na doca).")
    add("  - Todas as features do modelo sao calculaveis com o que a API recebe")
    add("    (temperatura e luminosidade). Agua livre ficou de fora por isso.")

    add("")
    add("9. LIMITACOES")
    add("-" * 78)
    add("  - Base SINTETICA: os perfis refletem as hipoteses do gerador. Precisam")
    add("    ser retreinados e reinterpretados com viagens reais.")
    add(f"  - Silhouette ~{sil_k:.2f}: os grupos se tocam, nao sao nuvens isoladas.")
    add("    Viagens de fronteira podem trocar de grupo com pequenas variacoes.")
    add("  - O K-Means supoe grupos aproximadamente esfericos e de tamanho")
    add("    parecido, e exige k definido antes do treino.")
    add("  - A estabilidade (secao 3) foi medida em bases sinteticas do mesmo")
    add("    gerador; com dados reais ela precisa ser medida de novo.")
    add("  - Os grupos descrevem o passado da viagem; nao preveem falha e nao")
    add("    substituem o semaforo, que continua sendo a regra de decisao.")
    add("  - Sem o registro da perda real no destino nao da para medir o prejuizo")
    add("    de cada perfil nem validar que a acao sugerida reduz perdas.")
    add("=" * 78)

    texto = "\n".join(linhas)
    print()
    print(texto)
    caminho = os.path.join(PASTA_SAIDA, "relatorio_perfis.txt")
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(texto + "\n")
    print(f"\n[SAIDA] Relatorio salvo: {caminho}")


# ===========================================================================
# MAIN
# ===========================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Agrupa viagens PlantSync por perfil de falha (K-Means).")
    parser.add_argument("--csv", metavar="PASTA",
                        help="Pasta com um CSV do ThingSpeak por viagem.")
    parser.add_argument("--viagens", type=int, default=140,
                        help="Viagens sinteticas a gerar (default: 140).")
    # k = 3: unica configuracao estavel sob variacao da semente (ver a secao
    # 3 do relatorio). k = 4 teve silhouette menor e o quarto grupo virava,
    # conforme a semente, so um corte por gravidade de outro perfil.
    parser.add_argument("--k", type=int, default=3,
                        help="Numero de grupos (default: 3; 0 = maior silhouette).")
    parser.add_argument("--limiar-desvio", type=float, default=1.0,
                        help="pct_fora_faixa minimo para entrar no agrupamento "
                             "(default: 1.0).")
    parser.add_argument("--semente", type=int, default=7,
                        help="Semente da base sintetica (default: 7).")
    args = parser.parse_args()

    print("=" * 78)
    print(" PLANTSYNC - Perfis de Falha por Viagem (K-Means)")
    print("=" * 78)

    if args.csv:
        viagens = carregar_pasta_csv(args.csv)
        fonte = f"CSVs reais em {args.csv}"
    else:
        print(f"[INFO ] Base sintetica: {args.viagens} viagens, semente {args.semente}.")
        viagens = gerar_base_sintetica(args.viagens, args.semente)
        fonte = f"sintetica ({args.viagens} viagens, semente {args.semente})"

    tabela = montar_tabela(viagens)

    # Recorte: so viagens com desvio relevante tem perfil de falha.
    no_treino = tabela["pct_fora_faixa"] > args.limiar_desvio
    X = tabela.loc[no_treino, FEATURES].to_numpy()
    if len(X) < 10:
        sys.exit(f"[ERRO] So {len(X)} viagens com desvio; poucas para agrupar.")
    print(f"[INFO ] {len(X)} de {len(tabela)} viagens com desvio relevante.")

    avaliacao = avaliar_k(X)
    k_max_sil = int(avaliacao.loc[avaliacao["silhouette"].idxmax(), "k"])
    k = args.k if args.k > 0 else k_max_sil
    print(f"[INFO ] k adotado = {k} (maior silhouette em k = {k_max_sil}).")

    modelo = criar_modelo(k).fit(X)
    Xp = modelo.named_steps["escala"].transform(X)
    grupos_treino = modelo.named_steps["kmeans"].labels_

    tabela["grupo"] = -1
    tabela.loc[no_treino, "grupo"] = grupos_treino

    centro_pad = modelo.named_steps["kmeans"].cluster_centers_
    centroides_pad = pd.DataFrame(centro_pad, columns=FEATURES)
    centroides_orig = pd.DataFrame(
        modelo.named_steps["escala"].inverse_transform(centro_pad), columns=FEATURES)
    leituras = interpretar_grupos(centroides_orig)
    rotulos = {g: leituras[g][0] for g in range(k)}
    tabela["perfil"] = tabela["grupo"].map(
        lambda g: "Sem desvio relevante" if g == -1 else rotulos[g])

    os.makedirs(PASTA_SAIDA, exist_ok=True)
    grafico_escolha_k(avaliacao, k, k_max_sil)
    cruz = grafico_clusters(tabela, Xp, grupos_treino, rotulos)

    caminho = os.path.join(PASTA_SAIDA, "perfis_tabela_viagens.csv")
    tabela.to_csv(caminho, index=False, encoding="utf-8", float_format="%.4f")
    print(f"[SAIDA] Tabela por viagem: {caminho}")

    exportar_modelo(modelo, centroides_orig, leituras, args.limiar_desvio, len(X))
    estabilidade = None
    if not args.csv:
        print(f"[INFO ] Teste de estabilidade: sementes {SEMENTES_ESTABILIDADE}...")
        estabilidade = testar_estabilidade(args.viagens, args.limiar_desvio)

    emitir_relatorio(tabela, avaliacao, k, k_max_sil, centroides_pad,
                     centroides_orig, leituras, cruz, args, fonte, estabilidade)

    print("\n[OK   ] Agrupamento concluido com sucesso.")


if __name__ == "__main__":
    main()
