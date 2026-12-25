# ADR: LinkedIn browser bridge via extensão MV3

## Status

Aceito (MVP).

## Contexto

O uPlay Leads já registra o canal `linkedin` em leads, empresas e toques, mas não lê nem envia
mensagens. O LinkedIn não oferece API pública de mensagens para contas comuns; as APIs de
parceiro têm escopo restrito e aprovação própria. O usuário quer:

- ler mensagens usando o **navegador já logado**;
- atualizar o pipeline a partir das conversas;
- enviar mensagens somente para contatos da sua rede (1º grau);
- usar o navegador para buscas e convites;
- possivelmente identificar novos leads.

## Decisão

Adotar uma **extensão de navegador (Chrome/Edge, Manifest V3)** chamada LinkedIn Bridge,
com o uPlay Leads como backend de decisão:

1. A extensão é um executor/observador “burro”: lê o DOM das páginas de mensagens, busca e
   perfil, e executa ações de uma fila do backend. Ela não guarda cookies nem senhas do
   LinkedIn e não usa APIs internas do LinkedIn.
2. O backend é a fonte da verdade: identidade do lead por URL de perfil, deduplicação de
   mensagens, outbox com aprovação, limites, intervalos, idempotência e regras de pipeline.
3. Mensagens têm trava dupla de 1º grau: o backend só enfileira quando o grau efetivo é
   `1st` e a extensão confere o perfil antes de enviar. Grau desconhecido bloqueia envio.
4. Convites são ações separadas, permitidas para não-conexões, com limite próprio e nota
   opcional.
5. Perfis capturados na busca entram em uma tabela de staging (`linkedin_candidates`) e só
   viram leads por importação explícita (ou convite, que importa antes).
6. Autenticação por token individual `adk_` com escopos `linkedin:read`/`linkedin:write`,
   emitido pelo próprio uPlay Leads.

## Alternativas consideradas

- **Playwright/Chromium persistente no servidor**: exigiria rodar navegador na
  infraestrutura, gerenciar perfis/sessões e provavelmente headless; mais frágil e com
  risco maior de bloqueio e vazamento de sessão. Rejeitado para o MVP.
- **API não oficial do LinkedIn (`/voyager/api/...`)**: dá dados estruturados, mas depende
  de cookies, tokens CSRF e endpoints internos que mudam sem aviso; maior superfície de
  risco e menos transparente. Rejeitado; a extensão lê o DOM e a abstração permite trocar o
  adaptador depois.
- **APIs de parceiro/terceiros (ex.: provedores de mensageria unificada)**: custo e
  dependência externa; podem ser avaliadas no futuro, especialmente para volume maior e
  conformidade contratual. Não são necessárias para o MVP.
- **Extensão + backend**: escolhida. Usa a sessão real do usuário, mantém os dados no
  uPlay Leads e permite controles rígidos de rede/limites.

## Consequências

Positivas:

- sem armazenamento de credenciais do LinkedIn no servidor;
- leitura e envio usam a própria interface que o usuário já utiliza;
- pipeline, histórico e governança ficam no uPlay Leads;
- extensão pequena e substituível; backend testável sem LinkedIn.

Negativas:

- seletores do DOM podem quebrar quando o LinkedIn muda o layout;
- exige o navegador do usuário aberto e logado;
- sujeito aos termos de uso e a limites/checkpoints do LinkedIn — automação continua sendo
  uma decisão de risco do operador;
- não cobre histórico completo nem anexos no MVP.

## Regras de pipeline

- mensagem recebida/enviada em lead `new` → `contacted`;
- resposta recebida adiciona `respondeu`;
- `auto_qualify_on_reply=true` e lead em `contacted` → `qualified`;
- nunca mexe em `proposal`, `won` ou `lost`;
- convite enviado → toque, tag `convite-enviado` e `new → contacted`;
- aceitação detectada (grau passa a `1st` via verificação/sync) → tag `conexao-aceita`.

## Follow-ups

- adaptadores de seletores versionados e teste com HTML gravado;
- ferramentas MCP para ler conversas e criar rascunhos (sem autoaprovação);
- anexos e detecção de aceitação de convite;
- suporte a Sales Navigator;
- relatórios de taxa de resposta por campanha/template;
- opção de e-mail/WhatsApp com o mesmo padrão de outbox.
