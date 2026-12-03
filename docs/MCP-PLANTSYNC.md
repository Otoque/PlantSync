# MCP local do PlantSync

O adaptador conecta agentes locais à API v1. O PlantSync é quem autoriza cada chamada. As permissões e o recurso ficam vinculados à credencial de integração, e o fluxo do lote pode impor regras adicionais.

## Instalação

Na raiz do repositório, com Python 3.11 ou superior:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools/requirements-mcp.txt
```

Crie uma credencial na tela de integrações do PlantSync. Configure as variáveis no ambiente privado de quem inicia o cliente MCP:

| Variável | Valor |
|---|---|
| `PLANTSYNC_MCP_TOKEN` | Credencial de integração, iniciada por `psi_`. |
| `PLANTSYNC_MCP_API_URL` | Origem da API desta versão do PlantSync. O padrão é `http://127.0.0.1:8000`. |
| `PLANTSYNC_MCP_EMPRESA_ID` | Opcional. A API usa a empresa da credencial e rejeita outra empresa. |

O cliente deve iniciar `python tools/plantsync_mcp.py` pelo transporte `stdio`. No Codex, por exemplo:

```toml
[mcp_servers.plantsync]
command = 'C:\caminho\PlantSync\.venv\Scripts\python.exe'
args = ['C:\caminho\PlantSync\tools\plantsync_mcp.py']
env_vars = ["PLANTSYNC_MCP_TOKEN", "PLANTSYNC_MCP_API_URL", "PLANTSYNC_MCP_EMPRESA_ID"]
```

Para um cliente Claude com MCP local, configure o mesmo executável e argumento e injete as variáveis no processo por um meio privado. Este adaptador não cria um endereço para o Claude Web.

## Ferramentas

| Ferramenta | Uso |
|---|---|
| `limites_credencial` | Informa empresa, direitos, recurso restrito e validade. |
| `consultar_lote` | Retorna o estado de um lote, inclusive monitoramento. |
| `consultar_dados` | Consulta resumo, frota, lotes, ambientes, sensores, frutas, medições, viagens, GPS, alertas e laudos. Aceita os filtros da rota. |
| `criar_lote` | Recebe o corpo de `POST /lotes` e uma chave de idempotência. |
| `avancar_etapa` | Recebe código, etapa, versão atual, chave de idempotência e dados adicionais da etapa. |
| `executar_operacao` | Edita lote, despacha viagem, registra leitura ou GPS, controla rastreio, sincroniza sensores ou trata alerta quando permitido. |

Comece chamando `limites_credencial`. Para escrita, consulte o estado e a versão antes da ação e reutilize a mesma chave somente em uma repetição do mesmo comando. As rotas que consultam o ThingSpeak preservam a deduplicação de leituras da API. O adaptador mantém as restrições da API para ações reservadas a uma sessão humana, como cadastrar ambientes, sensores ou viagens.

Exemplos de argumentos:

- `consultar_dados`: `{"consulta":"medicoes","identificador":"PS-1234","filtros":{"limit":20}}`
- `criar_lote`: `{"dados":{"fruitId":"uva","client":"Comprador","destination":"Recife","environmentId":1},"chave":"criar-lote-2026-001"}`
- `avancar_etapa`: `{"codigo":"PS-1234","etapa":"carregar","versao":1,"dados":{"tripId":"V-001","environmentId":2},"chave":"carregar-2026-001"}`

Consulte [API operacional](API-OPERACAO.md) para os campos de cada operação. Para executar os testes do protocolo, instale também as dependências de `back_end/requirements.txt` no ambiente de teste.
