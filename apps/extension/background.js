/* uPlay Leads LinkedIn Bridge service worker.
 * Polls the uPlay Leads outbox, executes one action at a time in a dedicated LinkedIn tab and
 * reports the result. Also syncs threads and discovered profiles when the user asks.
 */

const DEFAULTS = {
  antleadsBaseUrl: 'https://lead.uplay.com.br',
  antleadsToken: '',
  enabled: true,
  autoSync: false,
  lastSyncAt: null,
  lastHeartbeatAt: null,
  workTabId: null,
  logs: [],
  batchStopRequested: false,
  contactBatchState: null,
};
const MAX_LOG_ENTRIES = 120;
const SYNC_MAX_CONVERSATIONS = 25;
const POLL_ALARM = 'antleads-poll';
const AUTO_SYNC_INTERVAL_MS = 6 * 60 * 60 * 1000;

let workChain = Promise.resolve();
let batchPromise = null;
let batchCancelRequested = false;
let batchKeepAliveTimer = null;

function startBatchKeepAlive() {
  if (batchKeepAliveTimer) return;
  batchKeepAliveTimer = setInterval(() => {
    try {
      chrome.runtime.getPlatformInfo(() => {});
    } catch {
      /* ignore */
    }
  }, 20000);
}

function stopBatchKeepAlive() {
  if (batchKeepAliveTimer) {
    clearInterval(batchKeepAliveTimer);
    batchKeepAliveTimer = null;
  }
}

function withWorkLock(task) {
  const run = workChain.then(task, task);
  workChain = run.catch(() => {});
  return run;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function getConfig() {
  return chrome.storage.local.get(DEFAULTS);
}

async function addLog(message) {
  const { logs } = await chrome.storage.local.get({ logs: [] });
  const next = [{ at: new Date().toISOString(), message: String(message) }, ...logs].slice(
    0,
    MAX_LOG_ENTRIES
  );
  await chrome.storage.local.set({ logs: next });
}

async function apiRequest(path, options = {}) {
  const config = await getConfig();
  if (!config.antleadsBaseUrl || !config.antleadsToken) {
    throw new Error('Configure a URL do uPlay Leads e o token da extensão.');
  }
  const base = config.antleadsBaseUrl.replace(/\/+$/, '');
  const response = await fetch(`${base}/api/v1${path}`, {
    method: options.method || 'GET',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      Authorization: `Bearer ${config.antleadsToken}`,
    },
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const raw = await response.text();
  let data = null;
  if (raw) {
    try {
      data = JSON.parse(raw);
    } catch {
      data = raw;
    }
  }
  if (!response.ok) {
    const detail =
      (data && typeof data === 'object' && data.detail) ||
      (typeof data === 'string' ? data : '') ||
      `HTTP ${response.status}`;
    const error = new Error(String(detail));
    error.status = response.status;
    throw error;
  }
  return data;
}

async function heartbeat() {
  const config = await getConfig();
  if (!config.antleadsToken || !config.enabled) return;
  const now = Date.now();
  if (config.lastHeartbeatAt && now - new Date(config.lastHeartbeatAt).getTime() < 4 * 60 * 1000) {
    return;
  }
  try {
    await apiRequest('/linkedin/heartbeat', {
      method: 'POST',
      body: {
        extension_version: chrome.runtime.getManifest().version,
        browser: navigator.userAgent,
      },
    });
    await chrome.storage.local.set({ lastHeartbeatAt: new Date().toISOString() });
  } catch (error) {
    await addLog(`Heartbeat falhou: ${error.message}`);
  }
}

function samePath(a, b) {
  try {
    const left = new URL(a);
    const right = new URL(b);
    const normalize = (pathname) => pathname.replace(/\/+$/, '') || '/';
    return left.origin === right.origin && normalize(left.pathname) === normalize(right.pathname);
  } catch {
    return a === b;
  }
}

function isExpectedTabUrl(currentUrl, expectedUrl) {
  if (samePath(currentUrl, expectedUrl)) return true;
  try {
    const current = new URL(currentUrl);
    const expected = new URL(expectedUrl);
    if (current.origin !== expected.origin) return false;
    const normalize = (pathname) => pathname.replace(/\/+$/, '') || '/';
    const currentPath = normalize(current.pathname);
    const expectedPath = normalize(expected.pathname);
    // LinkedIn redirects member-id profile URLs (/in/ACoAA...) to the public
    // vanity URL (/in/name-surname-123) when the session is authenticated.
    if (/^\/in\/[^/]+$/i.test(expectedPath)) {
      return /^\/in\/[^/]+$/i.test(currentPath);
    }
    if (/^\/in\/[^/]+\/overlay\/contact-info$/i.test(expectedPath)) {
      return /^\/in\/[^/]+\/overlay\/contact-info$/i.test(currentPath);
    }
    if (expectedPath === '/messaging') {
      return currentPath === '/messaging';
    }
    const expectedThread = expectedPath.match(/^\/messaging\/thread\/([^/]+)\/?$/i);
    const currentThread = currentPath.match(/^\/messaging\/thread\/([^/]+)\/?$/i);
    if (expectedThread && currentThread) {
      return decodeURIComponent(expectedThread[1]) === decodeURIComponent(currentThread[1]);
    }
    const expectedCompany = expectedPath.match(/^\/company\/([^/]+)(?:\/.*)?$/i);
    const currentCompany = currentPath.match(/^\/company\/([^/]+)(?:\/.*)?$/i);
    if (expectedCompany && currentCompany) {
      return expectedCompany[1].toLowerCase() === currentCompany[1].toLowerCase();
    }
  } catch {
    /* fall through to exact comparison */
  }
  return false;
}

function canonicalProfileUrl(value) {
  try {
    const url = new URL(value);
    const parts = url.pathname.split('/').filter(Boolean);
    const index = parts.indexOf('in');
    if (index === -1 || !parts[index + 1]) return null;
    return `https://www.linkedin.com/in/${parts[index + 1]}`;
  } catch {
    return null;
  }
}

function normalizeCompanyLinkedinUrl(value) {
  const raw = String(value || '').trim();
  if (!raw) return null;
  try {
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    const host = url.hostname.toLowerCase();
    if (host !== 'linkedin.com' && host !== 'www.linkedin.com') return null;
    const parts = url.pathname.split('/').filter(Boolean);
    const index = parts.indexOf('company');
    if (index === -1 || !parts[index + 1]) return null;
    return `https://www.linkedin.com/company/${parts[index + 1]}`;
  } catch {
    return null;
  }
}

function normalizeCompanyMatchText(value) {
  return String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function chooseCompanySearchMatch(companies, companyName) {
  const query = normalizeCompanyMatchText(companyName);
  if (!query || !Array.isArray(companies) || !companies.length) return null;
  const queryTokens = query.split(' ').filter((token) => token.length > 1);
  const scored = [];
  for (const company of companies) {
    const name = normalizeCompanyMatchText(company?.name);
    if (!name) continue;
    let score = 0;
    if (name === query) {
      score = 100;
    } else if (name.startsWith(query) || query.startsWith(name)) {
      score = 85;
    } else if (name.includes(query) || query.includes(name)) {
      score = 80;
    } else {
      const nameTokens = name.split(' ').filter((token) => token.length > 1);
      const overlap = queryTokens.filter((token) => nameTokens.includes(token)).length;
      if (overlap > 0 && (overlap === queryTokens.length || overlap === nameTokens.length)) {
        score = 60 + overlap;
      }
    }
    if (score > 0) scored.push({ company, score });
  }
  if (!scored.length) return null;
  scored.sort(
    (a, b) =>
      b.score - a.score ||
      normalizeCompanyMatchText(a.company.name).length -
        normalizeCompanyMatchText(b.company.name).length
  );
  const best = scored[0];
  const tied = scored.filter(
    (item) => item.score === best.score && item.company.linkedin_url !== best.company.linkedin_url
  );
  if (tied.length > 1 && best.score < 100) return null;
  return best.company;
}

async function ensureWorkTab() {
  const { workTabId } = await chrome.storage.local.get({ workTabId: null });
  if (workTabId) {
    try {
      const tab = await chrome.tabs.get(workTabId);
      if (tab && tab.url && tab.url.includes('linkedin.com')) return tab.id;
    } catch {
      /* tab closed */
    }
  }
  const tab = await chrome.tabs.create({
    url: 'https://www.linkedin.com/messaging/',
    active: false,
  });
  await chrome.storage.local.set({ workTabId: tab.id });
  return tab.id;
}

async function waitForTab(tabId, expectedUrl, timeoutMs = 30000) {
  const started = Date.now();
  let lastCurrent = '';
  while (Date.now() - started < timeoutMs) {
    if (batchCancelRequested && batchPromise) {
      throw new Error('Captura em lote interrompida.');
    }
    let tab;
    try {
      tab = await chrome.tabs.get(tabId);
    } catch {
      throw new Error('A aba de trabalho do LinkedIn foi fechada.');
    }
    const current = tab.pendingUrl || tab.url || '';
    lastCurrent = current;
    if (
      current.includes('/login') ||
      current.includes('/authwall') ||
      current.includes('/checkpoint')
    ) {
      throw new Error('Sessão do LinkedIn não autenticada ou bloqueada.');
    }
    if (tab.status === 'complete' && isExpectedTabUrl(current, expectedUrl)) return tab;
    await sleep(500);
  }
  throw new Error(
    `Tempo esgotado aguardando ${expectedUrl} (URL atual: ${lastCurrent || 'desconhecida'})`
  );
}

async function navigateAndWait(tabId, url, timeoutMs = 30000) {
  await chrome.tabs.update(tabId, { url, active: false });
  await waitForTab(tabId, url, timeoutMs);
  await waitForContentScript(tabId);
}

async function sendToTab(tabId, message, timeoutMs = 5000) {
  const call = chrome.tabs.sendMessage(tabId, message);
  const timeout = new Promise((_, reject) =>
    setTimeout(() => reject(new Error('Tempo esgotado falando com a página do LinkedIn.')), timeoutMs)
  );
  return Promise.race([call, timeout]);
}

async function waitForContentScript(tabId) {
  let lastError = null;
  for (let attempt = 0; attempt < 12; attempt += 1) {
    if (batchCancelRequested && batchPromise) {
      throw new Error('Captura em lote interrompida.');
    }
    try {
      const response = await sendToTab(tabId, { type: 'PING' }, 2000);
      if (response && response.ok) return;
    } catch (error) {
      lastError = error;
    }
    await sleep(700);
  }
  throw new Error(
    `Não foi possível conectar ao content script do LinkedIn: ${lastError?.message || 'sem resposta'}`
  );
}

function normalizeResult(response) {
  if (!response) {
    return { status: 'failed', detail: 'Sem resposta da página do LinkedIn.' };
  }
  if (response.ok && !response.status) {
    return { ...response, status: 'done' };
  }
  return response;
}

async function executeAction(action) {
  const payload = action.payload || {};
  const target =
    action.action_type === 'message' && payload.thread_url
      ? payload.thread_url
      : payload.profile_url;
  if (!target) {
    return { ok: false, status: 'failed', detail: 'URL de destino ausente na ação.' };
  }
  const tabId = await ensureWorkTab();
  await navigateAndWait(tabId, target);
  let currentAction = action;
  let lastResponse = null;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    let response;
    try {
      response = await sendToTab(
        tabId,
        { type: 'EXECUTE_ACTION', action: currentAction },
        45000
      );
    } catch (error) {
      response = { ok: false, status: 'failed', detail: String(error?.message || error) };
    }
    response = normalizeResult(response);
    lastResponse = response;
    if (response.stage === 'navigate' && response.url) {
      await navigateAndWait(tabId, response.url);
      currentAction = {
        ...currentAction,
        payload: { ...currentAction.payload, thread_url: response.url },
      };
      continue;
    }
    if (response.stage === 'clicked') {
      await sleep(2200);
      try {
        await waitForContentScript(tabId);
      } catch {
        /* navigation may still be in progress */
      }
      continue;
    }
    break;
  }
  if (lastResponse && lastResponse.stage && lastResponse.stage !== 'done') {
    return {
      ok: false,
      status: 'failed',
      detail: 'Não foi possível concluir a ação na página do LinkedIn.',
      connection_degree: lastResponse.connection_degree || null,
    };
  }
  return lastResponse || { ok: false, status: 'failed', detail: 'Sem resposta do LinkedIn.' };
}

async function reportResult(action, response) {
  const result = normalizeResult(response);
  const status = ['done', 'failed', 'blocked'].includes(result.status)
    ? result.status
    : result.ok
      ? 'done'
      : 'failed';
  const body = {
    status,
    external_message_id: result.external_message_id || null,
    sent_at: result.sent_at || new Date().toISOString(),
    connection_degree: result.connection_degree || null,
    detail: result.detail || null,
    thread_url: result.thread_url || null,
    thread_key: result.thread_key || null,
  };
  await apiRequest(`/linkedin/actions/${action.id}/complete`, { method: 'POST', body });
  await addLog(
    `${action.action_type} ${status}${result.detail ? `: ${result.detail}` : ''}`
  );
}

async function pollActions() {
  const config = await getConfig();
  if (!config.antleadsToken || !config.enabled) return { processed: 0 };
  const data = await apiRequest('/linkedin/actions?status=queued&limit=5');
  const actions = data?.actions || [];
  if (!actions.length) return { processed: 0 };
  let processed = 0;
  // The backend enforces one executing action at a time and the minimum interval.
  const action = actions[0];
  try {
    await apiRequest(`/linkedin/actions/${action.id}/claim`, { method: 'POST' });
  } catch (error) {
    await addLog(`Fila: ${error.message}`);
    return { processed: 0 };
  }
  try {
    const response = await executeAction(action);
    await reportResult(action, response);
    processed = 1;
  } catch (error) {
    await addLog(`Erro ao executar ${action.action_type}: ${error.message}`);
    try {
      await reportResult(action, {
        ok: false,
        status: 'failed',
        detail: String(error?.message || error),
      });
    } catch (reportError) {
      await addLog(`Falha ao reportar resultado: ${reportError.message}`);
    }
  }
  return { processed };
}

function selectConversationsForSync(entries, limit) {
  const items = Array.isArray(entries) ? entries : [];
  const safeLimit = Math.max(1, Number(limit) || SYNC_MAX_CONVERSATIONS);
  const byRecent = (left, right) =>
    (Number(right?.last_activity_at) || 0) - (Number(left?.last_activity_at) || 0);
  const unread = items.filter((entry) => Boolean(entry?.unread)).sort(byRecent);
  const others = items.filter((entry) => !entry?.unread).sort(byRecent);
  const ordered = [...unread, ...others];
  const selected = ordered.slice(0, safeLimit);
  const selectedUnread = selected.filter((entry) => Boolean(entry?.unread)).length;
  return {
    selected,
    totalUnread: unread.length,
    selectedUnread,
  };
}

async function syncConversations(maxConversations = SYNC_MAX_CONVERSATIONS, options = {}) {
  const config = await getConfig();
  if (!config.antleadsToken) throw new Error('Configure o token da extensão.');
  const limit = Math.max(1, Math.min(Number(maxConversations) || SYNC_MAX_CONVERSATIONS, 100));
  const diagnosticEnabled = Boolean(options.diagnostic);
  const syncId = `sync-${Date.now().toString(36).slice(-5)}`;
  const tabId = await ensureWorkTab();
  const unreadUrl = 'https://www.linkedin.com/messaging/?filter=unread';
  await addLog(`[${syncId}] Abrindo filtro de não lidas...`);
  await navigateAndWait(tabId, unreadUrl, 45000);
  const openedTab = await chrome.tabs.get(tabId).catch(() => null);
  await addLog(`[${syncId}] Página aberta: ${openedTab?.url || 'URL desconhecida'}`);
  let scan = { conversations: [], debug: {} };
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const response = await sendToTab(
        tabId,
        {
          type: 'SCAN_CONVERSATION_LIST',
          maxItems: 300,
          diagnostic: diagnosticEnabled,
        },
        45000
      );
      if (response) scan = response;
    } catch (error) {
      scan = {
        conversations: [],
        debug: { error: String(error?.message || error) },
      };
    }
    if ((scan.conversations || []).length) break;
    await sleep(1500);
  }
  const scanDebug = scan?.debug || {};
  await addLog(
    `[${syncId}] Scan: encontradas=${(scan?.conversations || []).length}, ` +
      `fonte=${scanDebug.source || 'dom'}, api=${scanDebug.apiConversations ?? 0} ` +
      `(vistas=${scanDebug.apiSeenRequests ?? 0}, respostas=${scanDebug.apiResponses ?? 0}` +
      `${scanDebug.apiError ? `, erro=${scanDebug.apiError}` : ''}), ` +
      `vistas=${scanDebug.totalSeen ?? 0}, nãoLidas=${scanDebug.unread ?? 0}, ` +
      `rolagens=${scanDebug.rounds ?? 0}, lista=${scanDebug.hasScrollContainer ? 'ok' : 'não'}, ` +
      `rawAnchors=${scanDebug.rawAnchors ?? '?'}, válidos=${scanDebug.validAnchors ?? '?'}` +
      `${scanDebug.containerClass ? `, container=${scanDebug.containerClass}` : ''}` +
      `${scanDebug.scrollTop !== null && scanDebug.scrollTop !== undefined ? `, scroll=${scanDebug.scrollTop}/${scanDebug.clientHeight}/${scanDebug.scrollHeight}` : ''}`
  );
  if ((scanDebug.invalidUrls || []).length) {
    await addLog(`[${syncId}] Links ignorados: ${scanDebug.invalidUrls.join(', ')}`);
  }
  if (scanDebug.error) {
    await addLog(`[${syncId}] Erro no scan: ${scanDebug.error}`);
  }
  if (scanDebug.apiDiagnostic) {
    const diag = scanDebug.apiDiagnostic;
    const threadIds = Array.isArray(diag.threadIds) ? diag.threadIds.join(', ') : '';
    await addLog(
      `[${syncId}] Diagnóstico messengerConversations: status=${diag.status ?? 0}, ` +
        `ok=${diag.ok ? 'sim' : 'não'}, conversas=${diag.count ?? 0}, ` +
        `unreadCount=${diag.unreadCount ?? 0}, nextCursor=${diag.nextCursor ?? 'null'}` +
        `${threadIds ? `, threads=[${threadIds}]` : ''}` +
        `${diag.error ? `, erro=${diag.error}` : ''}`
    );
  }
  const entries = scan?.conversations || [];
  const { selected, totalUnread, selectedUnread } = selectConversationsForSync(entries, limit);
  if (!entries.length) {
    const debug = scanDebug;
    await addLog(
      `Nenhuma conversa não lida encontrada no filtro de Mensagens ` +
        `(${debug.url || debug.path || 'página desconhecida'}, ` +
        `apiVistas=${debug.apiSeenRequests ?? 0}, apiRespostas=${debug.apiResponses ?? 0}, ` +
        `apiConversas=${debug.apiConversations ?? 0}` +
        `${debug.apiError ? `, apiErro=${debug.apiError}` : ''}, ` +
        `vistas=${debug.totalSeen ?? 0}, ` +
        `rolagens=${debug.rounds ?? 0}, lista=${debug.hasScrollContainer ? 'ok' : 'não'}, ` +
        `rawAnchors=${debug.rawAnchors ?? '?'}, título="${debug.title || ''}", ` +
        `texto="${debug.textSample || ''}"` +
        `${debug.error ? `, erro=${debug.error}` : ''})`
    );
    await chrome.storage.local.set({ lastSyncAt: new Date().toISOString() });
    return {
      conversations: 0,
      messages: 0,
      conversations_seen: 0,
      conversations_selected: 0,
      unread_found: 0,
      unread_synced: 0,
      remaining_unread: 0,
      remaining_conversations: 0,
      no_unread: true,
    };
  } else {
    await addLog(
      `Filtro não lidas: ${entries.length} conversa(s) encontrada(s) ` +
        `(fonte=${scanDebug.source || 'dom'}); ` +
        `sincronizando ${selected.length} (${selectedUnread} não lida(s))...`
    );
  }
  let totalConversations = 0;
  let totalMessages = 0;
  let unreadSynced = 0;
  for (let index = 0; index < selected.length; index += 1) {
    const entry = selected[index];
    const position = `${index + 1}/${selected.length}`;
    let synced = false;
    try {
      await addLog(`[${syncId}] Thread ${position} abrindo: ${entry.url}`);
      await navigateAndWait(tabId, entry.url);
      const openedThread = await chrome.tabs.get(tabId).catch(() => null);
      const payload = await sendToTab(tabId, { type: 'SYNC_CURRENT_THREAD' }, 60000);
      const messageCount = payload?.messages?.length || 0;
      await addLog(
        `[${syncId}] Thread ${position} lida: nome="${payload?.participant_name || ''}", ` +
          `grau=${payload?.connection_degree || '-'}, mensagens=${messageCount}, ` +
          `url=${payload?.thread_url || openedThread?.url || '?'}`
      );
      if (payload && (messageCount || payload.participant_name)) {
        const result = await apiRequest('/linkedin/sync/conversations', {
          method: 'POST',
          body: { conversations: [payload], client_sync_id: syncId },
        });
        const createdConversations =
          (result.conversations_created || 0) + (result.conversations_updated || 0);
        totalConversations += createdConversations;
        totalMessages += result.messages_created || 0;
        synced = true;
        await addLog(
          `[${syncId}] Thread ${position} salva: conversas=${createdConversations}, ` +
            `mensagensNovas=${result.messages_created || 0}, ` +
            `ignoradas=${result.messages_skipped || 0}`
        );
      } else {
        await addLog(`[${syncId}] Thread ${position} sem mensagens e sem nome; ignorada.`);
      }
    } catch (error) {
      await addLog(`[${syncId}] Thread ${position} erro (${entry.url}): ${error.message}`);
    }
    if (synced && entry.unread) unreadSynced += 1;
    await sleep(1800 + Math.random() * 1600);
  }
  const remainingUnread = Math.max(0, totalUnread - unreadSynced);
  const remainingConversations = Math.max(0, entries.length - selected.length);
  const summaryParts = [
    `Sincronização concluída: ${totalConversations} conversa(s), ${totalMessages} mensagem(ns) nova(s).`,
  ];
  if (totalUnread > 0) {
    summaryParts.push(`Não lidas sincronizadas: ${unreadSynced}/${totalUnread}.`);
    if (remainingUnread > 0) {
      summaryParts.push(`${remainingUnread} não lida(s) restante(s) para o próximo clique.`);
    }
  } else if (remainingConversations > 0) {
    summaryParts.push(`${remainingConversations} conversa(s) restante(s) na lista.`);
  }
  await chrome.storage.local.set({ lastSyncAt: new Date().toISOString() });
  await addLog(summaryParts.join(' '));
  return {
    conversations: totalConversations,
    messages: totalMessages,
    conversations_seen: entries.length,
    conversations_selected: selected.length,
    unread_found: totalUnread,
    unread_synced: unreadSynced,
    remaining_unread: remainingUnread,
    remaining_conversations: remainingConversations,
  };
}

async function captureSearchResults() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.id || !tab.url || !tab.url.includes('linkedin.com/search')) {
    throw new Error(
      'Abra a página de busca de pessoas do LinkedIn ' +
        '(linkedin.com/search/results/people) na aba ativa antes de capturar. ' +
        'No popup, use o botão “Abrir busca de pessoas do LinkedIn”.'
    );
  }
  let extraction;
  try {
    extraction = await sendToTab(tab.id, { type: 'EXTRACT_SEARCH_RESULTS', max: 50 }, 15000);
  } catch (error) {
    throw new Error(`Não foi possível ler a página de busca: ${error.message}`);
  }
  const profiles = extraction?.profiles || [];
  if (!profiles.length) {
    throw new Error('Nenhum perfil encontrado nesta página de busca.');
  }
  const result = await apiRequest('/linkedin/discoveries', {
    method: 'POST',
    body: { profiles, source_query: extraction.source_query || tab.url },
  });
  await addLog(
    `Busca capturada: ${result.created} novo(s), ${result.updated} atualizado(s), ${result.duplicates} já existente(s).`
  );
  return result;
}

async function captureContactInfoFromTab(tabId, profileUrl) {
  const cleanProfileUrl = String(profileUrl || '').trim().replace(/\/+$/, '');
  if (!cleanProfileUrl || !cleanProfileUrl.includes('linkedin.com/in/')) {
    throw new Error('Perfil sem URL válida do LinkedIn.');
  }
  await navigateAndWait(tabId, cleanProfileUrl);
  let captured;
  try {
    captured = await sendToTab(tabId, { type: 'CAPTURE_CONTACT_INFO' }, 25000);
  } catch (error) {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    const resolvedProfileUrl =
      canonicalProfileUrl(tab?.url || tab?.pendingUrl || '') || cleanProfileUrl;
    const overlayUrl = `${resolvedProfileUrl}/overlay/contact-info/`;
    if (!tab || !isExpectedTabUrl(tab.url || '', overlayUrl)) {
      await navigateAndWait(tabId, overlayUrl);
    }
    await waitForContentScript(tabId);
    captured = await sendToTab(tabId, { type: 'CAPTURE_CONTACT_INFO' }, 25000);
  }
  if (!captured || !captured.ok) {
    throw new Error(captured?.detail || 'Não foi possível ler Dados de contato.');
  }
  return captured;
}

async function captureProfileContactForLead(profileUrl, leadId, leadName) {
  const tabId = await ensureWorkTab();
  const captured = await captureContactInfoFromTab(tabId, profileUrl);
  const result = await apiRequest('/linkedin/profile/contact', {
    method: 'POST',
    body: {
      profile_url: captured.profile_url || profileUrl,
      lead_id: leadId || null,
      name: captured.name || leadName || null,
      headline: captured.headline || null,
      title: captured.title || null,
      company: captured.company || null,
      city: captured.city || null,
      emails: captured.emails || [],
      phones: captured.phones || [],
      websites: captured.websites || [],
      address: captured.address || null,
      aniversario: captured.aniversario || null,
      linkedin_connected_at: captured.linkedin_connected_at || null,
      connection_degree: captured.connection_degree || null,
      apply: true,
      only_missing: false,
    },
  });
  await addLog(
    `Lead atualizado pelo LinkedIn: ${
      (result.updated_fields || []).join(', ') || 'nenhum campo novo'
    }.`
  );
  return { result };
}

async function captureCompanyPageFromTab(tabId, targetUrl) {
  await navigateAndWait(tabId, targetUrl);
  let captured;
  try {
    captured = await sendToTab(tabId, { type: 'CAPTURE_COMPANY_INFO' }, 25000);
  } catch (error) {
    await waitForContentScript(tabId);
    captured = await sendToTab(tabId, { type: 'CAPTURE_COMPANY_INFO' }, 25000);
  }
  if (!captured || !captured.ok) {
    throw new Error(captured?.detail || 'Não foi possível ler a página da empresa no LinkedIn.');
  }
  return captured;
}

async function captureCompanyProfileForCompany(companyId, companyName, linkedinUrl) {
  if (!companyId) {
    throw new Error('Empresa sem cadastro persistido para atualizar.');
  }
  const cleanName = String(companyName || '').trim();
  let targetUrl = normalizeCompanyLinkedinUrl(linkedinUrl);
  const tabId = await ensureWorkTab();
  if (!targetUrl) {
    if (!cleanName) {
      throw new Error('Informe o nome ou o link do LinkedIn da empresa.');
    }
    const searchUrl = `https://www.linkedin.com/search/results/companies/?keywords=${encodeURIComponent(
      cleanName
    )}`;
    await navigateAndWait(tabId, searchUrl);
    let extraction;
    try {
      extraction = await sendToTab(tabId, { type: 'EXTRACT_COMPANY_SEARCH_RESULTS', max: 10 }, 15000);
    } catch (error) {
      throw new Error(`Não foi possível ler a busca de empresas do LinkedIn: ${error.message}`);
    }
    const match = chooseCompanySearchMatch(extraction?.companies || [], cleanName);
    if (!match || !match.linkedin_url) {
      throw new Error(
        `Não encontrei uma página de empresa correspondente a "${cleanName}" no LinkedIn. Informe o link do LinkedIn da empresa e tente novamente.`
      );
    }
    targetUrl = normalizeCompanyLinkedinUrl(match.linkedin_url) || match.linkedin_url;
  }
  const captured = await captureCompanyPageFromTab(tabId, targetUrl);
  const result = await apiRequest('/linkedin/company/profile', {
    method: 'POST',
    body: {
      company_id: companyId,
      name: captured.name || cleanName || null,
      linkedin: captured.linkedin_url || targetUrl,
      sector: captured.sector || null,
      city: captured.city || null,
      site: captured.site || null,
      apply: true,
    },
  });
  await addLog(
    `Empresa atualizada pelo LinkedIn: ${
      (result.updated_fields || []).join(', ') || 'nenhum campo novo'
    }.`
  );
  return { result };
}

async function captureProfileContact() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (
    !tab ||
    !tab.id ||
    !tab.url ||
    !/^https:\/\/www\.linkedin\.com\/in\//.test(tab.url)
  ) {
    throw new Error('Abra um perfil do LinkedIn (/in/...) na aba ativa antes de capturar.');
  }
  let captured;
  try {
    captured = await sendToTab(tab.id, { type: 'CAPTURE_CONTACT_INFO' }, 20000);
  } catch (error) {
    throw new Error(`Não foi possível ler o perfil: ${error.message}`);
  }
  if (!captured || !captured.ok) {
    throw new Error(captured?.detail || 'Não foi possível capturar os dados de contato.');
  }
  const payload = {
    profile_url: captured.profile_url,
    name: captured.name || null,
    headline: captured.headline || null,
    emails: captured.emails || [],
    phones: captured.phones || [],
    websites: captured.websites || [],
    address: captured.address || null,
    aniversario: captured.aniversario || null,
    linkedin_connected_at: captured.linkedin_connected_at || null,
    connection_degree: captured.connection_degree || null,
  };
  const result = await apiRequest('/linkedin/profile/contact', {
    method: 'POST',
    body: { ...payload, apply: false },
  });
  await addLog(
    result.matched
      ? `Dados de contato capturados para ${result.lead_name || payload.profile_url}.`
      : 'Dados de contato capturados, mas nenhum lead correspondente foi encontrado.'
  );
  return { result, payload };
}

async function setContactBatchState(state) {
  await chrome.storage.local.set({ contactBatchState: state });
  return state;
}

async function runContactBatch(maxProfiles = 25) {
  const state = {
    running: true,
    total: 0,
    processed: 0,
    filled: 0,
    updated: 0,
    noData: 0,
    skipped: 0,
    failed: 0,
    current: '',
    startedAt: new Date().toISOString(),
    finishedAt: null,
    canceled: false,
    lastDetail: '',
    errors: [],
  };
  batchCancelRequested = false;
  startBatchKeepAlive();
  try {
    const limit = Math.max(1, Math.min(Number(maxProfiles) || 25, 100));
    const data = await apiRequest(`/linkedin/profile/contact/targets?limit=${limit}`);
    const targets = data?.targets || [];
    state.total = targets.length;
    if (!targets.length) {
      await addLog('Captura em lote: nenhum lead com e-mail/telefone faltando.');
      return state;
    }
    await setContactBatchState(state);
    const tabId = await ensureWorkTab();
    for (const target of targets) {
      const stop = await chrome.storage.local.get({ batchStopRequested: false });
      if (stop.batchStopRequested) {
        state.canceled = true;
        break;
      }
      state.current = target.name || target.lead_id;
      state.lastDetail = '';
      await setContactBatchState(state);
      try {
        const profileUrl = String(target.linkedin_url || '').replace(/\/+$/, '');
        if (!profileUrl) throw new Error('Perfil sem URL do LinkedIn.');
        const captured = await captureContactInfoFromTab(tabId, profileUrl);
        const result = await apiRequest('/linkedin/profile/contact', {
          method: 'POST',
          body: {
            profile_url: captured.profile_url || target.linkedin_url,
            name: captured.name || target.name || null,
            headline: captured.headline || null,
            title: captured.title || null,
            company: captured.company || null,
            city: captured.city || null,
            emails: captured.emails || [],
            phones: captured.phones || [],
            websites: captured.websites || [],
            address: captured.address || null,
            aniversario: captured.aniversario || null,
            linkedin_connected_at: captured.linkedin_connected_at || null,
            connection_degree: captured.connection_degree || null,
            apply: true,
            only_missing: true,
          },
        });
        if (!result?.matched) {
          throw new Error(result?.detail || 'Lead não encontrado para este perfil.');
        }
        if (result.skipped) {
          state.skipped = (state.skipped || 0) + 1;
          state.lastDetail = result.detail || 'Perfil fora da rede; ignorado.';
        } else {
          const updated = result.updated_fields || [];
          if (updated.length) state.updated += 1;
          if (updated.some((field) => field === 'email' || field === 'phone')) {
            state.filled += 1;
          } else {
            state.noData += 1;
          }
          state.lastDetail =
            result.detail ||
            (updated.length ? `Atualizado: ${updated.join(', ')}` : 'Nenhum dado novo');
        }
      } catch (error) {
        const detail = String(error?.message || error);
        if (/Captura em lote interrompida/i.test(detail)) {
          state.canceled = true;
          state.lastDetail = 'Parada solicitada pelo usuário.';
          await setContactBatchState(state);
          break;
        }
        state.failed += 1;
        state.errors = [...state.errors.slice(-19), `${target.name}: ${detail}`];
        state.lastDetail = detail;
        await addLog(`Lote: ${target.name}: ${detail}`);
        if (/Sessão do LinkedIn não autenticada|checkpoint|authwall|login/i.test(detail)) {
          state.processed += 1;
          state.canceled = true;
          await setContactBatchState(state);
          break;
        }
      }
      state.processed += 1;
      await setContactBatchState(state);
      await sleep(2500 + Math.random() * 1500);
    }
  } catch (error) {
    state.lastDetail = String(error?.message || error);
    state.errors = [...state.errors.slice(-19), state.lastDetail];
  } finally {
    stopBatchKeepAlive();
    state.running = false;
    state.current = '';
    state.finishedAt = new Date().toISOString();
    await setContactBatchState(state);
    await addLog(
      `Captura em lote ${state.canceled ? 'interrompida' : 'concluída'}: ` +
        `${state.processed}/${state.total} perfis, ${state.filled} com e-mail/telefone, ` +
        `${state.noData} sem dados novos, ${state.skipped || 0} fora da rede, ${state.failed} falha(s).`
    );
  }
  return state;
}

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name !== POLL_ALARM) return;
  await heartbeat();
  await withWorkLock(async () => {
    try {
      await pollActions();
    } catch (error) {
      await addLog(`Poll falhou: ${error.message}`);
    }
  });
  const config = await getConfig();
  if (config.enabled && config.autoSync && config.antleadsToken) {
    const last = config.lastSyncAt ? new Date(config.lastSyncAt).getTime() : 0;
    if (Date.now() - last > AUTO_SYNC_INTERVAL_MS) {
      await withWorkLock(async () => {
        try {
          await syncConversations(10, { diagnostic: false });
        } catch (error) {
          await addLog(`Auto-sync falhou: ${error.message}`);
        }
      });
    }
  }
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  const { workTabId } = await chrome.storage.local.get({ workTabId: null });
  if (tabId === workTabId) {
    await chrome.storage.local.set({ workTabId: null });
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || !message.type) return;
  const respond = (fn) => {
    Promise.resolve()
      .then(fn)
      .then((value) => sendResponse({ ok: true, ...value }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  };

  if (message.type === 'GET_STATE') {
    return respond(async () => {
      const config = await getConfig();
      return {
        config: {
          antleadsBaseUrl: config.antleadsBaseUrl,
          enabled: config.enabled,
          autoSync: config.autoSync,
          hasToken: Boolean(config.antleadsToken),
          lastSyncAt: config.lastSyncAt,
          lastHeartbeatAt: config.lastHeartbeatAt,
          logs: config.logs || [],
          version: chrome.runtime.getManifest().version,
        },
      };
    });
  }
  if (message.type === 'GET_REMOTE_STATUS') {
    return respond(async () => {
      await heartbeat();
      const status = await apiRequest('/linkedin/status');
      const config = await getConfig();
      return {
        status,
        lastHeartbeatAt: config.lastHeartbeatAt,
        lastSyncAt: config.lastSyncAt,
        logs: config.logs || [],
      };
    });
  }
  if (message.type === 'SAVE_CONFIG') {
    return respond(async () => {
      const updates = {};
      if (typeof message.antleadsBaseUrl === 'string') {
        updates.antleadsBaseUrl = message.antleadsBaseUrl.trim().replace(/\/+$/, '');
      }
      if (typeof message.antleadsToken === 'string') {
        updates.antleadsToken = message.antleadsToken.trim();
      }
      if (typeof message.enabled === 'boolean') updates.enabled = message.enabled;
      if (typeof message.autoSync === 'boolean') updates.autoSync = message.autoSync;
      await chrome.storage.local.set(updates);
      return { saved: true };
    });
  }
  if (message.type === 'SYNC_NOW') {
    return respond(async () => {
      const result = await withWorkLock(() =>
        syncConversations(message.maxConversations || SYNC_MAX_CONVERSATIONS, {
          diagnostic: true,
        })
      );
      return { result };
    });
  }
  if (message.type === 'CAPTURE_SEARCH') {
    return respond(async () => {
      const result = await captureSearchResults();
      return { result };
    });
  }
  if (message.type === 'POLL_NOW') {
    return respond(async () => {
      await heartbeat();
      const result = await withWorkLock(() => pollActions());
      return { result };
    });
  }
  if (message.type === 'CAPTURE_PROFILE_CONTACT') {
    return respond(async () => captureProfileContact());
  }
  if (message.type === 'APPLY_PROFILE_CONTACT') {
    return respond(async () => {
      if (!message.payload || !message.payload.profile_url) {
        throw new Error('Nenhum dado capturado para aplicar.');
      }
      const result = await apiRequest('/linkedin/profile/contact', {
        method: 'POST',
        body: { ...message.payload, apply: true },
      });
      await addLog(
        `Dados de contato aplicados: ${
          (result.updated_fields || []).join(', ') || 'nenhuma alteração'
        }.`
      );
      return { result };
    });
  }
  if (message.type === 'CAPTURE_PROFILE_CONTACT_FOR_LEAD') {
    return respond(async () => {
      if (batchPromise) {
        throw new Error('Aguarde a captura em lote terminar antes de atualizar um lead.');
      }
      if (!message.profileUrl) {
        throw new Error('Informe a URL do LinkedIn do lead.');
      }
      return await withWorkLock(() =>
        captureProfileContactForLead(message.profileUrl, message.leadId, message.leadName)
      );
    });
  }
  if (message.type === 'CAPTURE_COMPANY_PROFILE_FOR_COMPANY') {
    return respond(async () => {
      if (batchPromise) {
        throw new Error('Aguarde a captura em lote terminar antes de atualizar uma empresa.');
      }
      if (!message.companyId) {
        throw new Error('Empresa sem cadastro persistido para atualizar.');
      }
      return await withWorkLock(() =>
        captureCompanyProfileForCompany(
          message.companyId,
          message.companyName,
          message.linkedinUrl
        )
      );
    });
  }
  if (message.type === 'START_CONTACT_BATCH') {
    return respond(async () => {
      if (batchPromise) {
        throw new Error('Já existe uma captura em lote em andamento.');
      }
      batchCancelRequested = false;
      const pending = await chrome.storage.local.get({ contactBatchState: null });
      if (pending.contactBatchState?.running) {
        // A fresh service worker can safely replace a stale "running" marker.
        await setContactBatchState({
          ...pending.contactBatchState,
          running: false,
          canceled: true,
          current: '',
          finishedAt: new Date().toISOString(),
          lastDetail: 'Captura anterior substituída por uma nova execução.',
        });
      }
      await chrome.storage.local.set({ batchStopRequested: false });
      const initialState = {
        running: true,
        total: 0,
        processed: 0,
        filled: 0,
        updated: 0,
        noData: 0,
        skipped: 0,
        failed: 0,
        current: 'Consultando leads...',
        startedAt: new Date().toISOString(),
        finishedAt: null,
        canceled: false,
        lastDetail: '',
        errors: [],
      };
      await setContactBatchState(initialState);
      const limit = Math.max(1, Math.min(Number(message.limit) || 25, 100));
      batchPromise = withWorkLock(() => runContactBatch(limit))
        .catch(() => null)
        .finally(() => {
          batchPromise = null;
        });
      return { started: true, state: initialState };
    });
  }
  if (message.type === 'STOP_CONTACT_BATCH') {
    return respond(async () => {
      batchCancelRequested = true;
      await chrome.storage.local.set({ batchStopRequested: true });
      const stored = await chrome.storage.local.get({ contactBatchState: null });
      if (stored.contactBatchState?.running && !batchPromise) {
        // The service worker was restarted while a batch was marked as running;
        // clear the stale state immediately so another capture can start.
        await setContactBatchState({
          ...stored.contactBatchState,
          running: false,
          canceled: true,
          current: '',
          finishedAt: new Date().toISOString(),
          lastDetail: 'Captura interrompida pelo usuário.',
        });
      } else if (stored.contactBatchState?.running) {
        await setContactBatchState({
          ...stored.contactBatchState,
          lastDetail: 'Parada solicitada; aguardando o perfil atual terminar...',
        });
      }
      return { stopping: true };
    });
  }
  if (message.type === 'GET_CONTACT_BATCH_STATE') {
    return respond(async () => {
      const stored = await chrome.storage.local.get({ contactBatchState: null });
      return { state: stored.contactBatchState };
    });
  }
  if (message.type === 'CONTENT_SYNC') {
    return respond(async () => {
      const config = await getConfig();
      if (!config.antleadsToken || !config.enabled || !message.payload) return { skipped: true };
      await withWorkLock(() =>
        apiRequest('/linkedin/sync/conversations', {
          method: 'POST',
          body: { conversations: [message.payload] },
        })
      );
      return { synced: true };
    });
  }
});

async function ensureDefaults() {
  const current = await chrome.storage.local.get(null);
  const missing = {};
  for (const [key, value] of Object.entries(DEFAULTS)) {
    if (!(key in current)) missing[key] = value;
  }
  if (Object.keys(missing).length) await chrome.storage.local.set(missing);
  const alarm = await chrome.alarms.get(POLL_ALARM);
  if (!alarm) {
    chrome.alarms.create(POLL_ALARM, { periodInMinutes: 1 });
  }
}

chrome.runtime.onInstalled.addListener(() => {
  ensureDefaults().catch(() => {});
});
chrome.runtime.onStartup.addListener(() => {
  ensureDefaults().catch(() => {});
});
ensureDefaults().catch(() => {});
