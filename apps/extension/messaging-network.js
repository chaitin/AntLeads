/* uPlay Leads LinkedIn Bridge - conversation discovery helper (MAIN world).
 *
 * LinkedIn renders its conversation list from a `messengerConversations` GraphQL
 * response, but the rendered rows no longer expose `/messaging/thread/<id>` links.
 * This script passively observes the responses that LinkedIn itself requests while
 * the user is already on `/messaging` and exposes only minimal conversation
 * metadata (thread URL, unread state, counts, timestamps) to `content.js`.
 *
 * During manual sync it can also run a single read-only diagnostic replay of the
 * same `messengerConversations` URL captured from the page (dynamic queryId and
 * mailbox URN), using `credentials: 'include'`. It never reads or logs cookies,
 * CSRF tokens, auth headers, query strings or message bodies.
 */

(() => {
  const CONTENT_SOURCE = 'uplay-leads-content';
  const NETWORK_SOURCE = 'uplay-leads-network';
  const MAX_CONVERSATIONS = 500;
  const state = {
    conversations: new Map(),
    meta: {
      seenRequests: 0,
      responses: 0,
      ok: false,
      error: null,
      updatedAt: null,
    },
  };
  let requestTemplate = null;
  const templateWaiters = new Set();
  const rawFetch =
    typeof window.fetch === 'function' ? window.fetch.bind(window) : null;

  function nowIso() {
    return new Date().toISOString();
  }

  function isConversationListRequest(input) {
    try {
      const raw =
        typeof input === 'string'
          ? input
          : input && typeof input.url === 'string'
            ? input.url
            : '';
      if (!raw) return false;
      const url = new URL(raw, window.location.href);
      if (!/\/voyager\/api\/voyagerMessagingGraphQL\/graphql\/?$/i.test(url.pathname)) {
        return false;
      }
      const queryId = url.searchParams.get('queryId') || '';
      return /^messengerConversations(?:\.|$)/.test(queryId);
    } catch {
      return false;
    }
  }

  function normalizeThreadUrl(conversationUrl, backendUrn) {
    const candidates = [];
    if (conversationUrl) candidates.push(conversationUrl);
    if (
      typeof backendUrn === 'string' &&
      /^urn:li:messagingThread:/i.test(backendUrn)
    ) {
      const id = backendUrn.slice('urn:li:messagingThread:'.length);
      if (id) candidates.push(`https://www.linkedin.com/messaging/thread/${id}/`);
    }
    for (const candidate of candidates) {
      try {
        const url = new URL(candidate, window.location.href);
        if (url.protocol !== 'https:') continue;
        if (url.hostname !== 'www.linkedin.com' && url.hostname !== 'linkedin.com') continue;
        const match = url.pathname.match(/^\/messaging\/thread\/([^/]+)\/?$/);
        if (!match) continue;
        const id = decodeURIComponent(match[1] || '').trim();
        if (!id || /^(new|create|compose)$/i.test(id)) continue;
        return `https://www.linkedin.com${url.pathname.replace(/\/+$/, '')}`;
      } catch {
        /* try the next candidate */
      }
    }
    return null;
  }

  function findConversationContainer(payload) {
    if (!payload || typeof payload !== 'object') return null;
    const direct = [
      payload?.data?.messengerConversationsBySearchCriteria,
      payload?.messengerConversationsBySearchCriteria,
    ];
    for (const container of direct) {
      if (container && Array.isArray(container.elements)) return container;
    }
    const data = payload.data;
    if (data && typeof data === 'object') {
      for (const value of Object.values(data)) {
        if (!value || !Array.isArray(value.elements)) continue;
        const looksLikeConversations = value.elements.some(
          (element) =>
            element &&
            typeof element.backendUrn === 'string' &&
            element.backendUrn.startsWith('urn:li:messagingThread:')
        );
        if (looksLikeConversations) return value;
      }
    }
    return null;
  }

  function findConversationElements(payload) {
    const container = findConversationContainer(payload);
    return container ? container.elements : null;
  }

  function sanitizeConversation(element) {
    if (!element || typeof element !== 'object') return null;
    const url = normalizeThreadUrl(element.conversationUrl, element.backendUrn);
    if (!url) return null;
    const unreadCount = Math.max(0, Number(element.unreadCount) || 0);
    return {
      url,
      unread: element.read === false || unreadCount > 0,
      unread_count: unreadCount,
      last_activity_at: Number(element.lastActivityAt) || null,
    };
  }

  function snapshot() {
    return {
      conversations: Array.from(state.conversations.values()),
      meta: { ...state.meta },
    };
  }

  function broadcast() {
    try {
      window.postMessage(
        { source: NETWORK_SOURCE, type: 'CAPTURED_CONVERSATIONS', state: snapshot() },
        window.location.origin
      );
    } catch {
      /* page may be navigating away */
    }
  }

  function captureRequestTemplate(input) {
    try {
      const raw =
        typeof input === 'string'
          ? input
          : input && typeof input.url === 'string'
            ? input.url
            : '';
      if (!raw || !isConversationListRequest(raw)) return;
      const url = new URL(raw, window.location.href);
      url.hash = '';
      requestTemplate = url.toString();
      for (const resolve of Array.from(templateWaiters)) resolve(true);
      templateWaiters.clear();
    } catch {
      /* ignore malformed request URL */
    }
  }

  function waitForRequestTemplate(timeoutMs = 8000) {
    if (requestTemplate) return Promise.resolve(true);
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        templateWaiters.delete(waiter);
        resolve(value);
      };
      const waiter = () => finish(true);
      const timer = setTimeout(() => finish(false), timeoutMs);
      templateWaiters.add(waiter);
    });
  }

  function markRequestSeen() {
    state.meta.seenRequests += 1;
    state.meta.updatedAt = nowIso();
    broadcast();
  }

  function mergeConversations(conversations) {
    for (const conversation of conversations) {
      if (!conversation) continue;
      const existing = state.conversations.get(conversation.url);
      if (!existing) {
        if (state.conversations.size >= MAX_CONVERSATIONS) continue;
        state.conversations.set(conversation.url, { ...conversation });
      } else {
        // The newest observed LinkedIn response is authoritative for read state.
        existing.unread = Boolean(conversation.unread);
        existing.unread_count = Math.max(0, Number(conversation.unread_count) || 0);
        existing.last_activity_at =
          Math.max(existing.last_activity_at || 0, conversation.last_activity_at || 0) || null;
      }
    }
  }

  function handleError(error) {
    state.meta.error = String(error?.message || error || 'erro ao ler resposta').slice(0, 160);
    state.meta.updatedAt = nowIso();
    broadcast();
  }

  function handlePayload(payload) {
    state.meta.responses += 1;
    state.meta.updatedAt = nowIso();
    const elements = findConversationElements(payload);
    if (!elements) {
      state.meta.error = 'Resposta de conversas sem elementos reconhecíveis.';
      broadcast();
      return;
    }
    const conversations = [];
    for (const element of elements) {
      const conversation = sanitizeConversation(element);
      if (conversation) conversations.push(conversation);
    }
    mergeConversations(conversations);
    state.meta.ok = true;
    if (conversations.length > 0) state.meta.error = null;
    broadcast();
  }

  function threadIdFromUrl(url) {
    try {
      const parsed = new URL(url);
      const match = parsed.pathname.match(/^\/messaging\/thread\/([^/]+)\/?$/);
      return match ? decodeURIComponent(match[1] || '') : null;
    } catch {
      return null;
    }
  }

  async function runMessengerDiagnostic() {
    if (!rawFetch) {
      return {
        ok: false,
        status: 0,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: 'fetch indisponível na página.',
      };
    }
    const templateReady = await waitForRequestTemplate(8000);
    if (!templateReady || !requestTemplate) {
      return {
        ok: false,
        status: 0,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: 'Requisição messengerConversations não observada na página.',
      };
    }
    let response;
    let abortTimer = null;
    try {
      const controller = typeof AbortController === 'function' ? new AbortController() : null;
      if (controller) {
        abortTimer = setTimeout(() => controller.abort(), 12000);
      }
      response = await rawFetch(requestTemplate, {
        method: 'GET',
        credentials: 'include',
        headers: { Accept: 'application/json' },
        signal: controller ? controller.signal : undefined,
      });
    } catch {
      return {
        ok: false,
        status: 0,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: 'Falha de rede no diagnóstico messengerConversations.',
      };
    } finally {
      if (abortTimer) clearTimeout(abortTimer);
    }
    const status = Number(response?.status) || 0;
    if (!response || !response.ok) {
      return {
        ok: false,
        status,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: status ? `HTTP ${status}` : 'Sem resposta do diagnóstico.',
      };
    }
    let payload;
    try {
      payload = await response.json();
    } catch {
      return {
        ok: false,
        status,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: 'Resposta do diagnóstico não é JSON válido.',
      };
    }
    const container = findConversationContainer(payload);
    if (!container) {
      return {
        ok: false,
        status,
        count: 0,
        unreadCount: 0,
        nextCursor: null,
        threadIds: [],
        conversations: [],
        error: 'Resposta sem lista de conversas reconhecível.',
      };
    }
    const conversations = [];
    const threadIds = [];
    let unreadCount = 0;
    for (const element of container.elements) {
      const conversation = sanitizeConversation(element);
      if (!conversation) continue;
      conversations.push(conversation);
      unreadCount += conversation.unread_count || 0;
      const threadId = threadIdFromUrl(conversation.url);
      if (threadId) threadIds.push(threadId);
    }
    const nextCursor =
      typeof container?.metadata?.nextCursor === 'string'
        ? container.metadata.nextCursor
        : null;
    // Diagnostic is read-only and must not feed conversation discovery.
    return {
      ok: true,
      status,
      count: conversations.length,
      unreadCount,
      nextCursor,
      threadIds: threadIds.slice(0, 25),
      conversations,
    };
  }

  const originalFetch = window.fetch;
  if (typeof originalFetch === 'function') {
    window.fetch = function patchedFetch(input, init) {
      if (!isConversationListRequest(input)) {
        return originalFetch.apply(this, arguments);
      }
      captureRequestTemplate(input);
      markRequestSeen();
      const pending = originalFetch.apply(this, arguments);
      return pending.then((response) => {
        try {
          if (response && typeof response.clone === 'function') {
            response
              .clone()
              .json()
              .then(handlePayload)
              .catch((error) => handleError(error));
          }
        } catch (error) {
          handleError(error);
        }
        return response;
      });
    };
  }

  const XHR = window.XMLHttpRequest;
  if (XHR && XHR.prototype) {
    const originalOpen = XHR.prototype.open;
    const originalSend = XHR.prototype.send;
    XHR.prototype.open = function patchedOpen(method, url) {
      try {
        const isTarget = isConversationListRequest(url);
        this.__uplayLeadsConversationRequest = isTarget;
        this.__uplayLeadsConversationRequestUrl = isTarget ? url : null;
      } catch {
        this.__uplayLeadsConversationRequest = false;
        this.__uplayLeadsConversationRequestUrl = null;
      }
      return originalOpen.apply(this, arguments);
    };
    XHR.prototype.send = function patchedSend() {
      if (this.__uplayLeadsConversationRequest) {
        captureRequestTemplate(this.__uplayLeadsConversationRequestUrl);
        markRequestSeen();
        this.addEventListener('load', () => {
          try {
            if (this.status >= 200 && this.status < 300) {
              if (this.responseType === '' || this.responseType === 'text') {
                handlePayload(JSON.parse(this.responseText));
              } else if (this.responseType === 'json') {
                handlePayload(this.response);
              } else {
                handleError(`Tipo de resposta não suportado: ${this.responseType}`);
              }
            } else {
              handleError(`HTTP ${this.status}`);
            }
          } catch (error) {
            handleError(error);
          }
        });
        this.addEventListener('error', () => handleError('erro de rede'));
      }
      return originalSend.apply(this, arguments);
    };
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    const data = event.data;
    if (!data || data.source !== CONTENT_SOURCE) return;
    if (data.type === 'GET_CAPTURED_CONVERSATIONS') {
      try {
        window.postMessage(
          { source: NETWORK_SOURCE, type: 'CAPTURED_CONVERSATIONS', state: snapshot() },
          window.location.origin
        );
      } catch {
        /* ignore */
      }
      return;
    }
    if (data.type === 'RUN_MESSENGER_DIAGNOSTIC') {
      const requestId = data.requestId ? String(data.requestId) : '';
      runMessengerDiagnostic()
        .then((result) => {
          window.postMessage(
            {
              source: NETWORK_SOURCE,
              type: 'MESSENGER_DIAGNOSTIC_RESULT',
              requestId,
              result,
            },
            window.location.origin
          );
        })
        .catch(() => {
          window.postMessage(
            {
              source: NETWORK_SOURCE,
              type: 'MESSENGER_DIAGNOSTIC_RESULT',
              requestId,
              result: {
                ok: false,
                status: 0,
                count: 0,
                unreadCount: 0,
                nextCursor: null,
                threadIds: [],
                conversations: [],
                error: 'Falha inesperada no diagnóstico.',
              },
            },
            window.location.origin
          );
        });
    }
  });
})();
