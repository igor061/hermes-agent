# Plane CLI

CLI em Python para consultar uma instância Plane self-hosted usando `X-API-Key`.

## Requisitos

- `PLANE_BASE_URL` ou `--base-url`
- `PLANE_API_KEY` ou `--api-key`

## Uso rápido

A CLI tenta carregar automaticamente `cli_hub/.env` antes de ler as variáveis do ambiente.

```bash
export PLANE_BASE_URL="https://plane.porv.net"
export PLANE_API_KEY="plane_api_xxx"

python -m cli_hub.plane_cli projects --workspace pessoal-igor
python -m cli_hub.plane_cli states --workspace pessoal-igor --project-id <project_id>
python -m cli_hub.plane_cli work-items --workspace pessoal-igor --project-id <project_id>
python -m cli_hub.plane_cli pending --workspace pessoal-igor
```

Se existir `cli_hub/.env`, você pode rodar sem exportar nada:

```bash
python -m cli_hub.plane_cli pending --workspace pessoal-igor
```

Depois de instalar o projeto, também fica disponível como:

```bash
plane-cli pending --workspace pessoal-igor
```

## Comandos

- `projects` — lista projetos do workspace
- `states` — lista estados de um projeto
- `work-items` — lista work-items de um projeto
- `pending` — resume itens pendentes por projeto, filtrando fora estados `completed` e `cancelled`

## Formatos

Por padrão a saída é em tabela. Para JSON:

```bash
plane-cli pending --workspace pessoal-igor --format json
```
