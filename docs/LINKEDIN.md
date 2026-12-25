# Integração LinkedIn (LinkedIn Bridge)

Integração do uPlay Leads com o LinkedIn usando o **navegador já logado do usuário**.
Não há login, senha, cookie ou sessão do LinkedIn armazenados no uPlay Leads. A extensão
de navegador (Chrome/Edge, Manifest V3) lê o DOM das páginas que o usuário já acessa e
executa apenas ações que o backend colocou na fila.

> **Importante:** mensagens são permitidas **somente para conexões de 1º grau**. O backend
> bloqueia a criação da ação quando o grau não está confirmado como `1st`, e a extensão
> confere o perfil novamente antes de abrir a caixa de mensagem. Convites de conexão são
> permitidos para perfis de 2º/3º grau, com limites próprios.

## Arquitetura

```
┌─────────────────────────── Navegador do usuário ───────────────────────────┐
│  LinkedIn (sessão logada)                                                  │
│      ▲  DOM / cliques humanos                                              │
│      │                                                                     │
│  content.js  ◄──── mensagens ────  background.js (service worker)          │
│  (lê thread,     ──── eventos ───►  fila, heartbeat, sync, captura         │
│   envia msg,                                                               │
│   convida, verifica grau)                                                  │
│  messaging-network.js (MAIN) — lê metadados da lista de conversas que o   │
│  próprio LinkedIn carrega e repassa apenas URLs/estado de leitura          │
└──────────────────────────────────────────┬─────────────────────────────────┘
                                           │ HTTPS + token individual adk_...
                                           ▼
┌────────────────────────────── uPlay Leads API ──────────────────────────────┐
│  /api/v1/linkedin/*                                                        │
│    sync de conversas   →  dedupe/matching por URL do LinkedIn              │
│    outbox de ações     →  guarda de 1º grau, limites, aprovação, idempotência│
│    descobertas         →  staging de perfis capturados na busca            │
│    pipeline            →  toques, tags, etapa e tarefas automáticas        │
└────────────────────────────────────────────────────────────────────────────┘
```

Componentes:

- `apps/extension/` — extensão MV3 (`manifest.json`, `background.js`, `content.js`,
  `messaging-network.js`, popup).
- `apps/api/routes/linkedin.py` — endpoints REST.
- `apps/api/services/linkedin.py` — regras de negócio, guardas e pipeline.
- `apps/api/models.py` — tabelas `linkedin_settings`, `linkedin_conversations`,
  `linkedin_messages`, `linkedin_actions`, `linkedin_candidates`.
- `apps/web/src/pages/LinkedInPage.tsx` — tela de operação no dashboard (`/linkedin`).
- `packages/core/models/linkedin.py` — enums, normalização de grau (`1st`/`2nd`/`3rd+`)
  e canonicalização de URL de perfil.

## Fluxos

### 1. Ler mensagens e atualizar o pipeline

1. O usuário abre o LinkedIn (Mensagens) ou usa “Sincronizar conversas” no popup.
2. No botão “Sincronizar conversas”, a extensão abre a lista de Mensagens com o filtro
   `?filter=unread`. As linhas renderizadas não expõem mais o link `/messaging/thread/<id>`,
   então `messaging-network.js` (content script em `world: "MAIN"`) observa passivamente a
   resposta de `messengerConversations` que o próprio LinkedIn carrega na página e repassa
   ao `content.js` apenas URL da thread, indicador de não lida, contagem e timestamps —
   nunca cookies, tokens, cabeçalhos ou corpo de mensagens. No **sync manual**, a extensão
   também executa um diagnóstico somente-leitura (`messengerConversations`) reutilizando a
   URL da requisição que a própria página já fez (assim `queryId` e `mailboxUrn` são
   dinâmicos), com `credentials: 'include'`, uma vez por execução. O log registra apenas
   status HTTP, quantidade de conversas, `unreadCount`, `nextCursor` e IDs das threads —
   sem corpo de mensagens, cookies, tokens ou cabeçalhos; o resultado do diagnóstico não
   alimenta a lista de conversas sincronizadas. O sync automático usa somente a observação
   passiva. O estado `read/unread` mais recente da resposta da API prevalece sobre
   heurísticas do DOM. Se necessário, a extensão clica em “Carregar mais conversas” ou rola
   a lista para carregar mais páginas e usa a varredura do DOM como fallback. Ela sincroniza até 25 conversas por
   execução (com atraso aleatório entre elas), informando quantas não lidas restaram. Cada
   thread é aberta no DOM, rolada para cima para carregar mensagens anteriores antes de
   enviar o snapshot ao backend (com limites de tempo e quantidade). A sincronização
   automática da conversa aberta lê apenas o trecho visível no momento.
3. O backend faz upsert por `(usuário, thread_key)` e deduplica mensagens por
   `external_id` estável ou por assinatura determinística normalizada (`dom:<sha256>`).
   Mensagens com ids estáveis distintos são preservadas mesmo quando o texto se repete.
   Ao criar ou vincular um lead a uma conversa já existente, as mensagens anteriores são
   marcadas como histórico (`is_history=true`) e não geram touches nem avanço de estágio;
   no snapshot que cria o lead, apenas a mensagem mais recente conta como ativa, e
   mensagens novas posteriores atualizam touches, tags, estágio e `lead.updated_at`.
4. Cada mensagem nova gera um toque `linkedin` no lead (ou na empresa, quando vinculado).
5. Regras de etapa:
   - mensagem recebida ou enviada com lead em `new` → `contacted`;
   - resposta recebida adiciona a tag `respondeu`;
   - opcionalmente (`auto_qualify_on_reply=true`), resposta em `contacted` → `qualified`;
   - nunca altera automaticamente `proposal`, `won` ou `lost`.
6. Mudanças de etapa criam as mesmas tarefas automáticas do fluxo manual.

Mensagens de participantes sem lead vinculado também são armazenadas na conversa, com o
nome do participante limpo de status, grau de conexão e headlines. O lead pode ser criado
manualmente na tela LinkedIn (“Criar lead”) ou automaticamente ao ativar
`auto_create_leads` (somente para conversas de 1º grau conhecido).

### 2. Enviar mensagem

1. Na tela `/linkedin`, o usuário escolhe uma conversa de 1º grau e escreve a mensagem.
2. O backend valida:
   - existência de lead/conversa;
   - grau efetivo `1st` (conversa e lead não podem se contradizer);
   - limite diário (`daily_message_limit`, padrão 20) e intervalo mínimo
     (`min_interval_seconds`, padrão 180 s);
   - mensagem não vazia, até 3.000 caracteres;
   - ausência de ação ativa idêntica.
3. A ação entra como `queued` (ou `pending_approval` quando `auto_approve=false` e
   `auto_send=false`).
4. A extensão reivindica a ação (`claim`), abre a conversa no LinkedIn, escreve e clica em
   enviar. Em seguida reporta `done`/`failed`/`blocked` (`complete`).
5. O backend grava a mensagem enviada, o toque e a etapa. Um sync posterior da mesma
   mensagem é deduplicado.

### 3. Perfis da busca no LinkedIn

1. O usuário faz a busca de pessoas normalmente no LinkedIn
   (`linkedin.com/search/results/people`) e mantém essa aba ativa.
2. No popup, “Capturar perfis da busca” lê os cartões de resultado da aba ativa; o botão
   “Abrir busca de pessoas do LinkedIn” abre a página correta.
3. O backend deduplica por URL de perfil:
   - já é lead → apenas atualiza o grau de conexão;
   - já é candidato → atualiza head/title/local;
   - novo → entra na aba “Perfis da busca” como candidato.
4. O usuário pode importar, dispensar ou convidar. “Convidar” importa o perfil como lead
   e coloca um convite na fila da extensão.

### 4. Dados de contato do perfil

1. Abra o perfil do contato no LinkedIn (conexão de 1º grau ou perfil visível).
2. No popup da extensão, clique em **Capturar dados do perfil**.
3. A extensão abre a janela **Dados de contato** do LinkedIn, lê e-mail, telefone, sites e
   endereço visíveis e envia para o backend.
4. O backend localiza o lead pela URL canônica do perfil e devolve uma **prévia** com
   valor atual × valor capturado. Nada é gravado ainda.
5. Revise a prévia no popup e clique em **Aplicar ao lead** para confirmar a gravação em
   `contact_info` (`email`, `phone`, `site`, `address`).
6. Perfis sem lead correspondente retornam aviso; importe/crie o lead antes de capturar.
   O LinkedIn só expõe os dados que o contato compartilhou/estão visíveis na sua conta.
7. Também funciona com a página `/in/<slug>/overlay/contact-info/` já aberta. Se o lead
   ainda tiver URL antiga (`/in/ACoAA...`) ou nome com texto de presença, o backend tenta
   um match único por nome e mostra `Nome`/`LinkedIn` na prévia para correção ao aplicar.
8. **Captura em lote:** o botão “Capturar em lote (e-mail/telefone)” no popup consulta
   `/profile/contact/targets`, visita até 25 perfis em sequência (com pausa aleatória de
   2,5–4 s) e aplica automaticamente apenas e-mail/telefone/site/endereço que estiverem
   vazios (`apply=true&only_missing=true`). O progresso fica salvo no navegador e pode ser
   interrompido pelo popup; perfis sem dados visíveis contam como “sem dados”.
9. **Somente 1º grau:** antes de abrir Dados de contato, a extensão verifica o grau do
   perfil. Perfis de 2º/3º grau são ignorados, o grau é salvo no lead e eles saem da fila
   de captura nas execuções seguintes. Leads já marcados como 2º/3º também são excluídos
   de `/profile/contact/targets`.

### 5. Convites de conexão

- Permitidos para leads/candidatos que não sejam 1º grau.
- Nota opcional limitada a 300 caracteres.
- Concluído com sucesso → toque “Convite de conexão enviado”, tag `convite-enviado` e
  etapa `new → contacted`.
- Aceite detectado (grau passa a `1st` via verificação, sincronização de conversa ou captura
  de dados do perfil) → tag `conexao-aceita`. O lead aparece na aba **Novos leads** do
  `/linkedin` (`GET /linkedin/new-leads`) somente quando também possui `convite-enviado`,
  ou seja, quando o convite foi enviado pelo uPlay Leads.
- Limite diário padrão: 10 convites.

## Guardas e segurança

| Guarda | Onde é aplicada |
| --- | --- |
| Mensagens somente para 1º grau | Backend (`create_action`, `claim_action`) e extensão (perfil/thread) |
| Nenhuma credencial do LinkedIn no servidor | Extensão usa o DOM da sessão do próprio usuário |
| API interna somente em diagnóstico manual autorizado | `messaging-network.js` reenvia no máximo uma vez a própria requisição `messengerConversations` da página, com `credentials: 'include'`; loga só status/contagens/cursor/IDs, nunca tokens ou conteúdo |
| Token individual por usuário | `adk_...` com escopos `linkedin:read` / `linkedin:write` |
| Aprovação opcional | Ações nascem `pending_approval` por padrão; `auto_send` desliga isso |
| Limites diários e intervalo | Backend, por usuário e tipo de ação |
| Idempotência | `idempotency_key` único por usuário e dedupe de mensagens |
| Uma ação por vez | `claim` serializa a execução; ações presas em `executing` por >15 min voltam para a fila |
| Falha/checkpoint do LinkedIn | Extensão detecta `/login`, `/authwall` e `/checkpoint` e reporta falha |
| Pausar integração | `enabled=false` bloqueia criação/execução de mensagens e convites |
| Sem scraping de não-conexões | Convites/descobertas são ações explícitas; mensagens exigem grau 1 |

A página `/linkedin` também permite gerar o token da extensão com os escopos corretos.

## API

Prefixo: `/api/v1/linkedin`. Aceita sessão do dashboard ou `Authorization: Bearer adk_...`.

| Método | Rota | Escopo | Descrição |
| --- | --- | --- | --- |
| GET | `/status` | linkedin:read | Resumo: conexão, conversas, candidatos, ações |
| GET | `/settings` | linkedin:read | Configurações e presença da extensão |
| PATCH | `/settings` | linkedin:write | Limites, flags e pausa |
| POST | `/heartbeat` | linkedin:write | Presença da extensão |
| POST | `/sync/conversations` | linkedin:write | Snapshot de threads/mensagens |
| GET | `/conversations` | linkedin:read | Lista de conversas |
| GET | `/conversations/{id}` | linkedin:read | Detalhe com mensagens |
| POST | `/conversations/{id}/import` | linkedin:write | Cria vincula lead para o participante |
| GET | `/actions` | linkedin:read | Fila/histórico de ações |
| POST | `/actions` | linkedin:write | Cria mensagem, convite ou verificação |
| POST | `/actions/{id}/approve` | linkedin:write | Aprova ação pendente |
| POST | `/actions/{id}/cancel` | linkedin:write | Cancela ação pendente/na fila |
| POST | `/actions/{id}/claim` | linkedin:write | Extensão reivindica a próxima ação |
| POST | `/actions/{id}/complete` | linkedin:write | Extensão reporta resultado |
| GET | `/new-leads` | linkedin:read | Leads convidados pelo CRM que aceitaram (`convite-enviado` + `conexao-aceita`/1º grau) |
| GET | `/discoveries` | linkedin:read | Perfis descobertos na busca |
| POST | `/discoveries` | linkedin:write | Captura perfis da busca |
| POST | `/discoveries/{id}/import` | linkedin:write | Importa como lead |
| POST | `/discoveries/{id}/dismiss` | linkedin:write | Dispensa perfil |
| POST | `/discoveries/{id}/invite` | linkedin:write | Importa e enfileira convite |
| GET | `/profile/contact/targets` | linkedin:read | Lista leads com URL do LinkedIn sem e-mail e/ou telefone |
| POST | `/profile/contact` | linkedin:write | Captura (prévia) e, com `apply=true`, aplica dados de contato visíveis de um perfil; `only_missing=true` preenche apenas campos vazios |

Exemplo de `POST /actions` para mensagem:

```json
{
  "action_type": "message",
  "conversation_id": "UUID-da-conversa",
  "message": "Olá Ana, tudo bem? Podemos conversar amanhã?",
  "auto_approve": true
}
```

## Instalação e uso

1. **Suba o backend atualizado** (as novas tabelas são criadas por `init_db` no startup).
2. **Rebuild do dashboard** para servir a página `/linkedin`:
   ```bash
   cd apps/web && pnpm build
   ```
3. **Instale a extensão**:
   - abra `chrome://extensions` (ou `edge://extensions`);
   - ative “Modo do desenvolvedor”;
   - “Carregar sem compactação” e selecione `apps/extension`.
4. **Gere o token** em `/linkedin` → Configuração → “Gerar token da extensão”
   (escopos `linkedin:read`, `linkedin:write`). Também é possível gerar em
   Configuração → MCP escolhendo “Integração LinkedIn”.
5. **Configure o popup**: URL do uPlay Leads (ex.: `https://lead.uplay.com.br`) e token.
   Para domínios diferentes dos já declarados no manifest, o Chrome pedirá permissão de
   acesso ao host.
6. **Sincronize**: abra o LinkedIn em Mensagens e clique em “Sincronizar conversas” no
   popup. A extensão usa uma aba de trabalho em segundo plano e pode ser fechada pelo
   usuário normalmente.
7. **Capture perfis da busca**: faça uma busca de pessoas no LinkedIn
   (`linkedin.com/search/results/people`), deixe a aba ativa e clique em “Capturar perfis
   da busca” no popup (ou use “Abrir busca de pessoas do LinkedIn” primeiro).
8. **Envie**: use a tela `/linkedin` (ou deixe ações na fila). A extensão precisa estar
   conectada e o navegador aberto.

O alarme do Chrome consulta a fila a cada minuto. O `autoSync` do popup sincroniza até 10
conversas a cada 6 horas quando ativado.

Para criar/vincular leads de conversas já sincronizadas (por exemplo, ao ativar
`auto_create_leads` em produção) use o comando administrativo com dry-run e relatório
confirmado; ele marca as mensagens existentes como histórico e não gera touches:

```bash
uv run --no-dev python -m apps.api.cli linkedin-backfill-leads --dry-run --report-file /tmp/linkedin-backfill.json
uv run --no-dev python -m apps.api.cli linkedin-backfill-leads --apply --confirm-report /tmp/linkedin-backfill.json
```

## Limitações conhecidas do MVP

- **Seletores do DOM**: o LinkedIn muda classes e estrutura com frequência. Os seletores
  estão centralizados no início de `apps/extension/content.js` (`..._SELECTORS` e
  `..._PATTERNS`). Se a leitura ou o envio pararem de funcionar, ajuste-os e recarregue a
  extensão.
- **Mensagens de histórico**: a sincronização lê as mensagens carregadas na thread
  (normalmente as mais recentes), não o histórico completo de anos.
- **Timestamps**: quando o LinkedIn não expõe um `<time datetime>`, a mensagem é datada no
  momento do sync.
- **Sem anexos/áudio/vídeo**: apenas texto.
- **Sales Navigator**: o manifest já injeta o content script em `/sales/*`, mas os
  seletores de busca são os da busca padrão de pessoas; Sales Navigator precisará de
  adaptação.
- **MCP**: as ferramentas MCP atuais continuam focadas em leads/empresas; a integração
  LinkedIn é operada pela página `/linkedin` e pela extensão. Os endpoints REST podem ser
  usados por automações futuras.
- **Não há webhook do LinkedIn**: a leitura depende de o navegador do usuário visitar ou
  sincronizar as conversas.

## Riscos e conformidade

Automação de ações no LinkedIn, mesmo via extensão no navegador do usuário e em ritmo
humano, pode contrariar os termos de uso do LinkedIn e sujeitar a conta a restrições ou
checkpoints. Este MVP mitiga o risco com:

- uso da sessão real do usuário, sem headless nem armazenamento de cookies;
- mensagens somente para 1º grau e ações explícitas;
- limites diários, intervalo mínimo e possibilidade de aprovação manual;
- interrupção imediata ao detectar login/checkpoint;
- nenhuma tentativa de contornar captcha ou bloqueios.

Recomendações operacionais: mantenha `auto_send=false` no início, comece com limites
baixos (ex.: 5–10 mensagens/dia), revise a fila, não envie mensagens idênticas em massa e
não use a integração para scraping de perfis fora da sua rede. A decisão está registrada
em [`docs/adr/ADR-linkedin-browser-bridge.md`](adr/ADR-linkedin-browser-bridge.md).

## Testes

```bash
pytest tests/test_linkedin_integration.py -q
```

Os testes cobrem normalização de grau/URL, sync idempotente, guarda de 1º grau, regras de
convite, descoberta/deduplicação/importação, limites diários/idempotência, verificação de
conexão, escopos do token e autenticação HTTP das rotas.
