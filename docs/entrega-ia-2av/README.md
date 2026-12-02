# Entrega de IA (2ª avaliação): perfis de falha por viagem

Camada de Machine Learning **não supervisionado** do PlantSync. Um K-Means agrupa
as viagens pelo **tipo de falha** da cadeia do frio e integra o resultado à API.

O semáforo do painel (VERDE, AMARELO, LARANJA, VERMELHO) mede **quanto** a carga
sofreu, pelos graus-hora. Ele não diz **por quê**. Duas viagens com o mesmo AMARELO
podem ter causas opostas (termostato desregulado, falha de refrigeração, porta
aberta na doca), e cada causa pede uma ação corretiva diferente. O perfil de falha
responde a essa pergunta.

Esta pasta é um **índice**. O código continua no lugar dele na arquitetura do
projeto, e os links abaixo levam a cada parte.

## Resultado em uma linha

Com k = 3, os grupos são **termostato desregulado (frio)**, **falha de refrigeração
(episódio único)** e **manuseio / aberturas de porta**. Os quatro níveis do semáforo
reúnem viagens de mais de um perfil, ou seja, o agrupamento acrescenta informação
ao semáforo em vez de repeti-lo. Detalhes em [`relatorio-perfis.txt`](relatorio-perfis.txt),
seções 2, 3 e 7.

## Artefatos desta pasta

| Arquivo | O que é |
|---|---|
| [`documentacao-tecnica.md`](documentacao-tecnica.md) | Documentação técnica da entrega |
| [`relatorio-perfis.txt`](relatorio-perfis.txt) | Cópia congelada da saída do script de treinamento |
| [`img/escolha-k.png`](img/escolha-k.png) | Cotovelo e silhouette de k = 2 a 8, com o k adotado e o máximo da métrica |
| [`img/clusters.png`](img/clusters.png) | Viagens no plano PCA e cruzamento semáforo × perfil |

## Onde está cada parte no código

### Treinamento (offline, com scikit-learn)

- [`analytics/perfis_viagem.py`](../../analytics/perfis_viagem.py): gera a base
  sintética, calcula as 7 features de composição, avalia k de 2 a 8 (inércia,
  silhouette e estabilidade entre sementes), treina o K-Means, gera os gráficos e
  o relatório e exporta o modelo para a API.
- [`analytics/requirements.txt`](../../analytics/requirements.txt): dependências do
  treinamento (`scikit-learn>=1.3` entra só aqui, não no backend).

### Modelo treinado

- [`back_end/modelos/perfis_centroides.json`](../../back_end/modelos/perfis_centroides.json):
  média e desvio padrão do `StandardScaler`, o centroide de cada grupo
  (padronizado e em unidades originais), o rótulo e a ação sugerida. É versionado:
  é o que a API usa.

### Inferência (na API, em Python puro)

- [`back_end/services/perfis.py`](../../back_end/services/perfis.py):
  `features_da_viagem` recalcula as 7 features de um lote reaproveitando as funções
  de `services/analise.py`; `perfil_do_lote` padroniza com a média e o desvio do
  JSON e devolve o grupo do centroide mais próximo (distância euclidiana), ou
  `None` quando o lote não tem desvio relevante.
- **Caminho usado pelo painel (API v1):** em
  [`back_end/services/operacao_monitoramento.py`, linhas 216–227](../../back_end/services/operacao_monitoramento.py#L216-L227),
  `dados_analise()` chama `perfil_do_lote` e acrescenta `perfil_id`, `perfil_rotulo` e
  `perfil_acao` ao `analysis` de `GET /api/v1/lotes/{codigo}/leituras`, que alimenta o
  detalhe do lote e o laudo. Documentado em [`docs/API-OPERACAO.md`](../API-OPERACAO.md).
- **Caminho da API anterior (sem `/v1`):** trechos alterados em
  [`back_end/services/analise.py`](../../back_end/services/analise.py):
  - [linhas 276–278](../../back_end/services/analise.py#L276-L278): `analise_sem_dados()`
    passa a devolver `perfil_id`, `perfil_rotulo` e `perfil_acao` como `None`.
  - [linhas 339–347](../../back_end/services/analise.py#L339-L347): `analisar_lote()`
    chama `perfil_do_lote` e acrescenta `perfil_id`, `perfil_rotulo` e `perfil_acao` ao
    retorno; o novo parâmetro opcional `fase` limita o perfil à fase 3.
  - Documentado em [`docs/api-contrato.md`](../api-contrato.md). Essas rotas respondem
    `410` depois que a operação por empresa é iniciada.
- Nenhum campo existente foi alterado em nenhum dos dois caminhos.

### Painel

- [`front_end/js/produto.js`](../../front_end/js/produto.js), função
  `analysisHTML`: acrescenta a linha "Perfil de falha" e a ação sugerida ao card
  "Risco acumulado", usado no lote e no laudo, sempre que o campo vem preenchido.
- **Quando o perfil é atribuído:** só com o lote na fase 3 (Recebido). O modelo foi
  treinado sobre viagens completas; numa viagem em andamento o diagnóstico ainda pode
  mudar. A regra fica no backend, em `perfil_liberado()` de
  [`back_end/services/perfis.py`](../../back_end/services/perfis.py), e vale para
  `analisar_lote(leituras, faixa, fase)` e para `dados_analise()` da v1. O lote da API
  anterior não tem fase: encerrado equivale à fase 3 (`fase_do_lote()` em
  [`back_end/services/lotes.py`](../../back_end/services/lotes.py)).

### Testes

- [`back_end/tests/test_perfis.py`](../../back_end/tests/test_perfis.py): viagem com
  frio cai no perfil de frio, viagem com aberturas de porta cai no perfil de
  manuseio, os dois perfis são diferentes, viagem sem desvio devolve `None`, e
  `analisar_lote()` traz o perfil. Os testes localizam os grupos pelo centroide, não
  pelo id, e por isso continuam válidos se o modelo for retreinado.
- [`back_end/tests/test_api_operacao.py`](../../back_end/tests/test_api_operacao.py),
  `test_perfil_de_falha_so_aparece_com_o_lote_recebido`: leva um lote com desvio
  por carregar, despachar e receber pela rota `/api/v1`, a mesma que o painel usa, e
  confere que o perfil vem vazio nas fases 0, 1 e 2 e preenchido na fase 3.
- [`back_end/tests/test_perfis.py`](../../back_end/tests/test_perfis.py) também cobre
  `analisar_lote(..., fase=3)` com perfil e as fases 0, 1 e 2 sem perfil.

### Demonstração no painel

- [`back_end/scripts/demo_perfis_de_falha.py`](../../back_end/scripts/demo_perfis_de_falha.py):
  com a API no ar, cria pela própria API três lotes de uva com 48 h de leituras
  simuladas (frio, calor e aberturas de porta). Cada um aparece no painel com o
  seu perfil. Os dados são fictícios e cada execução cria lotes novos.

## Como reproduzir

```bash
# Treinamento: regenera gráficos, relatório e o JSON do modelo
cd analytics
pip install -r requirements.txt
python perfis_viagem.py

# Testes do backend
cd ../back_end
pytest

# Ver no painel: com a API e o painel no ar, crie os lotes de demonstração
python scripts/demo_perfis_de_falha.py
```

As saídas do script vão para `analytics/outputs/`, que não é versionada. Os arquivos
desta pasta são a cópia congelada da execução usada na entrega (semente 7,
140 viagens, k = 3).

## Decisões de projeto que a avaliação deve conhecer

- **Features de composição, não de tamanho.** Graus-hora, minutos fora da faixa e
  número de aberturas crescem juntos com a gravidade; com eles o K-Means só
  separaria "leve × grave", repetindo o semáforo.
- **k = 3, e não o maior silhouette.** O maior silhouette ocorre em k = 4; k = 3 fica
  1,0% abaixo. Só k = 2 e k = 3 se sustentam nas seis sementes testadas, e k = 2 junta
  calor e frio no mesmo grupo. Relatório, seções 2 e 3.
- **Água livre fora do modelo.** A API não recebe esse sensor. Treinar com ela seria
  train/serve skew: o modelo em produção não seria o que foi avaliado. Sem ela, API
  e script atribuem o mesmo grupo em 117 de 117 viagens.
- **Base sintética.** Os perfis precisam ser retreinados e revalidados com viagens
  reais. Relatório, seção 9.
