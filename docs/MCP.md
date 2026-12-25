# uPlay Leads MCP Server

An MCP (Model Context Protocol) server that lets AI clients such as Claude Code,
Claude Desktop and Gemini CLI read and update the uPlay Leads lead base.

## Architecture

- **MCP server**: `apps/mcp/server.py` (official `mcp` Python SDK v2, `MCPServer`).
- **REST client / tools**: `apps/mcp/client.py`, `apps/mcp/service.py`.
- **Backend access**: the MCP server calls the uPlay Leads REST API using a scoped
  API key (`MCP_API_KEY` on the backend, `ANTLEADS_API_KEY` on the MCP server).
  The API key only authorizes `/api/v1/leads*`, `/api/v1/companies*`,
  `/api/v1/tasks*`, `/api/v1/funnel*` and `/api/v1/automation*`; admin/data/auth
  routes still require a logged-in user session. Company read tools require
  `leads:read`; company writes require `leads:write`; touches record the acting
  API key user as `author`.
- **Client authentication**: every HTTP request to `/mcp` requires
  `Authorization: Bearer <token>`. Tokens are individual API keys generated
  in **Configuration → MCP** (`adk_...`, hashed in the database, with optional
  expiry, per-minute rate limit, rotate and revoke).
- **Deployment**: a second container `antleads-mcp` using the same image, routed
  by Traefik on `https://<domain>/mcp`.

## Tools

| Tool | Description |
| --- | --- |
| `list_leads` | List leads with optional `search`, `stage`, `source`, `owner`, `limit`. |
| `get_lead` | Get a lead by ID with contact info, next message and touches/interactions (`touches` alias). |
| `create_lead` | Create a lead (name, source, stage, score, value, owner, next action, LinkedIn, site, birthday, next message, contacts, tags, notes, optional touches). |
| `update_lead` | Update only provided fields; contact fields are merged into `contact_info`, `aniversario`, `proximaMensagem`/`next_message` and optional `touches` are supported. |
| `add_lead_interaction` | Register a touch/interaction (`call`, `email`, `whatsapp`, `linkedin`, `linkedin_inmail`, `meeting`, `phone`, `note`) with `summary` and full `text`. |
| `delete_lead` | Permanently delete a lead by ID (cannot be undone); its own touches are removed and the persisted company remains. |
| `list_companies` | List persisted companies with negotiation fields and contact/touch counts. |
| `get_company` | Get a company by ID with contacts, decision roles and consolidated touch timeline (`touches` alias for `timeline`). |
| `create_company` | Create a company with canonical stage, owner, value, next action/message, next touch date and optional archive timestamp. |
| `update_company` | Update canonical company fields; linked contact mirrors are synchronized in the same transaction. Empty string clears dates/message/archive. |
| `add_company_contact` | Add a contact with title, decision role (`decision_maker`, `influencer`, `user`, `other`), contact fields and tags. |
| `update_company_contact` | Update contact title, decision role, contact fields, notes and tags inside a company. |
| `add_company_touch` | Add a company timeline touch (optionally linked to a contact) with channel `linkedin`, `linkedin_inmail`, `email`, `whatsapp`, `phone` or `meeting`; author comes from the acting API key user. |
| `list_team_users` | Team usernames/responsible names that can be assigned to leads. |
| `get_lead_stats` | Aggregate stats by stage/source/priority, average score and pipeline value. |
| `list_lead_options` | Valid stages, sources, interaction types and field hints. |

Valid stages: `new`, `contacted`, `qualified`, `proposal`, `won`, `lost`
(`archived` merged into `lost`). Valid interaction types/channels: `call`, `email`,
`whatsapp`, `linkedin`, `linkedin_inmail`, `meeting`, `phone`, `note`.
For linked contacts, `stage`, `owner`, `estimated_value`, `next_action_date` and
`next_message` are mirrors of the persisted company; `create_lead` links or creates
the company by normalized name and `update_lead` delegates negotiation-field changes
to the company. Changing `contact_info.company` re-links the contact through the same
helper; historical touches keep their original `company_id`, and deleting a contact
removes only its own touches (company-level touches remain). Contacts without a company
stay with `company_id = NULL` and keep their own legacy fields.

`proximaMensagem`/`next_message` (max 2000 chars), `contact_info.linkedin` (normalized to
`https://www.linkedin.com/...`), `contact_info.site` and short text `contact_info.aniversario`
(e.g. `16 de outubro`) are accepted on create/update; `touches` accepts objects with
`channel`/`type`/`canal`,
`date`/`data`, `summary`/`resumo` and `text`/`texto`. `create_lead` defaults `owner` to
the authenticated API key user, adds an automatic client tag (`Claude`, `Gemini`
or `ChatGPT`, detected from the MCP `clientInfo`, falling back to the API key
name) and calculates `score` with the rule-based scoring algorithm when `score`
is omitted; `update_lead` and `add_lead_interaction` keep
the existing values unless explicitly changed. `delete_lead` is destructive and
removes the lead and its interactions/tasks.

## Environment variables

Backend service (`antleads`):

| Variable | Purpose |
| --- | --- |
| `MCP_API_KEY` | Static key accepted as `Authorization: Bearer ...` on scoped `/api/v1` routes. |

MCP service (`antleads-mcp`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `ANTLEADS_API_URL` | `http://127.0.0.1:8000` | Internal uPlay Leads API URL (`http://antleads:8000` in compose). |
| `ANTLEADS_API_KEY` | empty | Must match backend `MCP_API_KEY`. |
| `MCP_TRANSPORT` | `streamable-http` | `streamable-http` or `stdio`. |
| `MCP_HOST` | `0.0.0.0` | Listen host for HTTP transport. |
| `MCP_PORT` | `8001` | Listen port for HTTP transport. |

## Individual API keys (Configuration → MCP)

Any authenticated user can open **Configuration → MCP** to manage their own keys:

- **Create**: name, expiry (30 days, 90 days, 1 year or never), scopes (`leads:read`/`leads:write`
  for MCP, `linkedin:read`/`linkedin:write` for the browser extension) and rate limit
  per minute (default 60). The full token (`adk_...`) is shown once.
- **Rotate**: replaces the token immediately; the old token stops working.
- **Revoke**: invalidates the key permanently.
- **Tracking**: prefix, created/expires/last used timestamps and status
  (`active`, `expired`, `revoked`) are listed in the table.
- **Verification**: the MCP server validates each request through the backend
  (`POST /api/v1/mcp/verify`, authenticated with `MCP_API_KEY`). The backend
  checks the SHA-256 token hash, expiry, revocation and the per-minute rate
  limit, then updates `last_used_at`. Individual `linkedin:*` tokens are also
  accepted directly on `/api/v1/linkedin/*` (see [`docs/LINKEDIN.md`](LINKEDIN.md)).
- Only the hash is stored in `mcp_api_keys`; plaintext tokens are never saved.

## Client configuration

Replace `TOKEN` with an individual `adk_...` token generated in Configuration → MCP.

### Claude Code

CLI:

```bash
claude mcp add --transport http antleads https://lead.uplay.com.br/mcp \
  --header "Authorization: Bearer TOKEN"
```

`.mcp.json` (project scope):

```json
{
  "mcpServers": {
    "antleads": {
      "type": "http",
      "url": "https://lead.uplay.com.br/mcp",
      "headers": {
        "Authorization": "Bearer TOKEN"
      }
    }
  }
}
```

### Claude Desktop

Remote MCP (Settings → Connectors → Add custom connector): URL
`https://lead.uplay.com.br/mcp`, authentication as a custom header
`Authorization: Bearer TOKEN`.

For local `claude_desktop_config.json` with `mcp-remote`:

```json
{
  "mcpServers": {
    "antleads": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://lead.uplay.com.br/mcp",
        "--header",
        "Authorization: Bearer TOKEN",
        "--no-oauth"
      ]
    }
  }
}
```

### Gemini CLI

`~/.gemini/settings.json` (or `.gemini/settings.json` in a project):

```json
{
  "mcpServers": {
    "antleads": {
      "httpUrl": "https://lead.uplay.com.br/mcp",
      "headers": {
        "Authorization": "Bearer TOKEN"
      },
      "timeout": 30000
    }
  }
}
```

`httpUrl` uses Streamable HTTP; `url` is for SSE.

### Local stdio transport

For a local Claude Desktop/Code process without exposing HTTP:

```json
{
  "mcpServers": {
    "antleads": {
      "command": "uv",
      "args": ["run", "--no-dev", "python", "-m", "apps.mcp.server"],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "ANTLEADS_API_URL": "http://127.0.0.1:8000",
        "ANTLEADS_API_KEY": "BACKEND_MCP_API_KEY"
      }
    }
  }
}
```

## Manual test

```bash
# Unauthorized request should return 401
curl -i -X POST https://lead.uplay.com.br/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'

# Authorized initialize (save mcp-session-id response header)
curl -i -X POST https://lead.uplay.com.br/mcp \
  -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

Rotate `MCP_API_KEY` and revoke/rotate the affected individual keys if they leak; update both containers
and client configs afterwards. Keep the tokens out of Git.

## Teste rápido no Claude

Depois de conectar, rode `/mcp` no Claude Code (ou abra os conectores no Claude
Desktop) e confirme que o servidor `antleads` aparece com as ferramentas.
Depois envie prompts como:

```text
Use a ferramenta list_lead_options do uPlay Leads e liste as etapas e origens válidas.
```

```text
Use create_lead para criar um lead de teste: nome "Teste Claude", origem "linkedin",
etapa "qualified", empresa "Teste", e-mail "teste.claude@exemplo.com".
```

```text
Use get_lead com o id retornado, depois update_lead para mudar a etapa para "proposal",
score para 80, responsável para "Ana Souza" e adicionar uma interação de ligação
com o texto "Primeiro contato" usando add_lead_interaction.
```

```text
Use list_leads com owner "Ana Souza" e depois get_lead_stats.
```

Confira o resultado em https://lead.uplay.com.br/leads e apague o lead de teste
pela interface (o MCP não expõe exclusão de leads).
