/* uPlay Leads LinkedIn Bridge content script.
 * Runs inside the user's logged-in LinkedIn tab. It never stores credentials and never
 * calls LinkedIn APIs directly; it only reads the visible DOM, reads conversation list
 * metadata that LinkedIn itself loads on the Messaging page (via messaging-network.js)
 * and clicks the same controls a human would use. Every outbound action still requires
 * backend approval/claim.
 */

(() => {
  const MESSAGE_ITEM_SELECTORS = [
    '.msg-s-message-list__event',
    '.msg-s-event-listitem',
  ];
  const MESSAGE_BODY_SELECTORS = [
    '.msg-s-event-listitem__body',
    '[data-test-id="message-body"]',
  ];
  const SENDER_SELECTORS = [
    '.msg-s-message-group__name',
    '[data-test-id="message-sender"]',
  ];
  const TIME_SELECTORS = ['time', '.msg-s-message-group__timestamp'];
  const DEGREE_SELECTORS = [
    '.dist-value',
    '[class*="dist-value"]',
    '.profile-topcard-person-entity__distance',
    '.entity-result__simple-insight',
  ];
  const PROFILE_LINK_SELECTORS = ['a[href*="/in/"]'];
  const MESSAGE_BUTTON_PATTERNS = [/\bmessage\b/i, /\bmensagem\b/i, /enviar mensagem/i];
  const CONNECT_BUTTON_PATTERNS = [/\bconnect\b/i, /\bconectar\b/i, /\bconvidar\b/i];
  const SEND_BUTTON_PATTERNS = [/\bsend\b/i, /\benviar\b/i];
  const ADD_NOTE_PATTERNS = [/add a note/i, /adicionar nota/i, /incluir nota/i];
  const SEND_WITHOUT_NOTE_PATTERNS = [/send without a note/i, /enviar sem nota/i];
  const PENDING_PATTERNS = [/\bpending\b/i, /\bpendente\b/i];
  const THREAD_HISTORY_MAX_ROUNDS = 20;
  const THREAD_HISTORY_MAX_MESSAGES = 300;
  const THREAD_HISTORY_TIMEOUT_MS = 40000;
  const THREAD_HISTORY_WAIT_MS = 2200;
  const CONVERSATION_SCAN_MAX_ROUNDS = 40;
  const CONVERSATION_SCAN_MAX_ITEMS = 300;
  const CONVERSATION_SCAN_TIMEOUT_MS = 30000;
  const CONVERSATION_SCAN_WAIT_MS = 900;
  const UNREAD_PATTERN = /unread|não[\s_-]?lid[ao]s?|nao[\s_-]?lid[ao]s?|no[\s_-]?leíd[ao]s?|sin[\s_-]?leer/i;
  const API_MESSAGE_SOURCE_CONTENT = 'uplay-leads-content';
  const API_MESSAGE_SOURCE_NETWORK = 'uplay-leads-network';
  const LOAD_MORE_CONVERSATIONS_PATTERNS = [
    /carregar mais conversas/i,
    /ver mais conversas/i,
    /load more conversations/i,
  ];
  const LOAD_OLDER_MESSAGE_PATTERNS = [
    /carregar mensagens anteriores/i,
    /ver mensagens anteriores/i,
    /mensagens anteriores/i,
    /load earlier messages/i,
    /load previous messages/i,
    /earlier messages/i,
    /previous messages/i,
  ];

  let lastHref = '';
  let parseScheduled = false;

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function queryFirst(root, selectors) {
    for (const selector of selectors) {
      const element = root.querySelector(selector);
      if (element) return element;
    }
    return null;
  }

  function queryAllUnique(root, selectors) {
    const seen = new Set();
    const results = [];
    for (const selector of selectors) {
      for (const element of root.querySelectorAll(selector)) {
        if (!seen.has(element)) {
          seen.add(element);
          results.push(element);
        }
      }
    }
    return results;
  }

  function textOf(element) {
    return (element?.innerText || element?.textContent || '').replace(/\s+/g, ' ').trim();
  }

  function isVisible(element) {
    if (!element) return false;
    const style = window.getComputedStyle(element);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function normalizeDegree(value) {
    if (!value) return null;
    const raw = String(value).toLowerCase().replace(/\s+/g, ' ');
    if (raw === '1st' || raw === '2nd' || raw === '3rd' || raw === '3rd+') return raw;
    if (/(?<!\d)1\s*(st|º|°|er)(?![a-z0-9])/.test(raw) || /(?<!\d)1\s*[º°]?\s*(grau|degree)/.test(raw)) {
      return '1st';
    }
    if (/(?<!\d)2\s*(nd|º|°|e)(?![a-z0-9])/.test(raw) || /(?<!\d)2\s*[º°]?\s*(grau|degree)/.test(raw)) {
      return '2nd';
    }
    if (/(?<!\d)3\s*(rd|º|°|e)\+?(?![a-z0-9])/.test(raw) || /(?<!\d)3\s*[º°]?\s*(grau|degree)/.test(raw)) {
      return '3rd+';
    }
    return null;
  }

  function cleanProfileName(value) {
    const raw = String(value || '').replace(/\s+/g, ' ').trim();
    if (!raw) return '';
    return raw
      .replace(
        /\s+(?:o\s+status\s+est[áa](?:\s+dispon[íi]vel|\s+on-?line|\s+online|\s+ativo(?:\s+agora)?|\s+ausente|\s+offline|\s+ocupad[oa])?|status\s+is\s+(?:online|offline|active|away|busy)|active\s+now|online\s+now|dispon[íi]vel(?:\s+agora)?|dispositivo\s+m[óo]vel|mobile\b|•\s*h[áa]\s+\d+.*|(?:(?:1\s*(?:st|º|°|er))|(?:2\s*(?:nd|º|°|e))|(?:3\s*(?:rd|º|°|e)\+?))(?:\s*grau|\s*degree)?|(?:1|2|3)\s*[º°]?\s*(?:grau|degree)\+?)(?!\w).*$/i,
        ''
      )
      .replace(/\s*\|\s*LinkedIn(?:\s*:.*)?$/i, '')
      .trim();
  }

  function readDegree(root = document) {
    for (const node of queryAllUnique(root, DEGREE_SELECTORS)) {
      const degree = normalizeDegree(textOf(node));
      if (degree) return degree;
    }
    const scopes =
      root === document
        ? [
            document.querySelector(
              '.pv-text-details__left-panel, .ph5.pb5, .pv-top-card, .profile-top-card'
            ),
            document.querySelector('main'),
          ].filter(Boolean)
        : [root];
    for (const scope of scopes) {
      const text = (scope.innerText || '').slice(0, 2500);
      const degree = normalizeDegree(text);
      if (degree) return degree;
      const match = text.match(/\b(1|2|3)\s*(?:st|nd|rd|º|°|er|e|grau|degree)\b/i);
      if (match) {
        const normalized = normalizeDegree(match[0]);
        if (normalized) return normalized;
      }
    }
    return null;
  }

  function canonicalProfileUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value, window.location.origin);
      const parts = url.pathname.split('/').filter(Boolean);
      const index = parts.indexOf('in');
      if (index === -1 || !parts[index + 1]) return null;
      return `https://www.linkedin.com/in/${parts[index + 1]}`;
    } catch {
      return null;
    }
  }

  function getSelfName() {
    const me = document.querySelector(
      'button.global-nav__me, .global-nav__me, [aria-label^="Eu:"], [aria-label^="Me:"]'
    );
    if (!me) return '';
    const label = me.getAttribute('aria-label') || me.innerText || '';
    return label.replace(/^(Eu|Me|Você|Voce)\s*[:·]?\s*/i, '').trim();
  }

  function parseTime(element) {
    if (!element) return null;
    const raw = element.getAttribute('datetime') || element.getAttribute('title') || element.innerText;
    if (!raw) return null;
    const parsed = new Date(raw);
    if (!Number.isNaN(parsed.getTime())) return parsed.toISOString();
    return null;
  }

  function findHeaderProfileLink() {
    const links = Array.from(document.querySelectorAll('a[href*="/in/"]'));
    return (
      links.find((link) => {
        if (link.closest('.msg-s-message-list') || link.closest('.msg-s-message-list__event')) {
          return false;
        }
        return Boolean(
          link.closest(
            '.msg-thread, .msg-conversations-container__conversation, .msg-overlay-conversation-bubble, .msg-entity-lockup, header'
          )
        );
      }) || null
    );
  }

  function findHeaderRoot() {
    return (
      document.querySelector('.msg-thread') ||
      document.querySelector('.msg-conversations-container__conversation') ||
      document.querySelector('.msg-overlay-conversation-bubble') ||
      null
    );
  }

  function getThreadId() {
    const match = window.location.pathname.match(/^\/messaging\/thread\/([^/]+)\/?$/);
    if (!match) return null;
    const threadId = decodeURIComponent(match[1] || '').trim();
    if (!threadId || /^(new|create|compose)$/i.test(threadId)) return null;
    return threadId;
  }

  function messageText(item) {
    const body =
      queryFirst(item, MESSAGE_BODY_SELECTORS) ||
      item.querySelector('[data-test-id*="message"], [class*="message-body"]');
    return body ? textOf(body) : '';
  }

  function messageItems() {
    for (const selector of MESSAGE_ITEM_SELECTORS) {
      const items = Array.from(document.querySelectorAll(selector)).filter(
        (item) => isVisible(item) && messageText(item)
      );
      if (items.length) return items;
    }
    return [];
  }

  function messageExternalId(item) {
    const target =
      item.closest('.msg-s-message-list__event') ||
      item;
    return (
      target.getAttribute('data-event-urn') ||
      target.getAttribute('data-id') ||
      item.getAttribute('data-event-urn') ||
      item.getAttribute('data-id') ||
      target.querySelector('[data-event-urn]')?.getAttribute('data-event-urn') ||
      null
    );
  }

  function inferDirection(item, sender, participantName, selfName, listRect) {
    const classes = `${item.className || ''} ${item.parentElement?.className || ''}`.toLowerCase();
    if (classes.includes('outbound') || classes.includes('self')) return 'outbound';
    if (classes.includes('inbound')) return 'inbound';
    if (selfName && sender && sender.toLowerCase() === selfName.toLowerCase()) return 'outbound';
    if (participantName && sender && sender.toLowerCase() === participantName.toLowerCase()) {
      return 'inbound';
    }
    const body = queryFirst(item, MESSAGE_BODY_SELECTORS) || item;
    const rect = body.getBoundingClientRect();
    if (listRect && rect.width > 0) {
      return rect.left + rect.width / 2 > listRect.left + listRect.width / 2
        ? 'outbound'
        : 'inbound';
    }
    return 'inbound';
  }

  function threadContext() {
    const headerRoot = findHeaderRoot();
    const header = headerRoot || document;
    const link = findHeaderProfileLink();
    const titleNode = queryFirst(header, [
      '.msg-entity-lockup__entity-title',
      '.msg-thread__link-to-profile span[aria-hidden="true"]',
      '.msg-thread__link-to-profile',
      '.msg-entity-lockup__title',
      '.msg-conversation-card__participant-names',
      'main h1',
      'main h2',
      'h2',
      'h3',
    ]);
    const linkNameNode = link?.querySelector('span[aria-hidden="true"]');
    const participantName = cleanProfileName(
      textOf(titleNode) || textOf(linkNameNode) || textOf(link)
    );
    const participantUrl = link ? canonicalProfileUrl(link.href) : null;
    const degree = headerRoot ? readDegree(headerRoot) : null;
    const selfName = getSelfName();
    const list = document.querySelector('.msg-s-message-list') || header;
    const listRect = list?.getBoundingClientRect() || null;
    const threadId = getThreadId();
    return {
      headerRoot,
      header,
      participantName,
      participantUrl,
      degree,
      selfName,
      listRect,
      threadId,
    };
  }

  function extractThreadMessages(context) {
    const items = messageItems();
    const messages = [];
    for (const item of items) {
      const text = messageText(item);
      if (!text) continue;
      const group = item.closest('.msg-s-message-group');
      const sender = textOf(queryFirst(group || item, SENDER_SELECTORS));
      const timeElement = queryFirst(group || item, TIME_SELECTORS);
      const sentAt = parseTime(timeElement);
      messages.push({
        external_id: messageExternalId(item),
        direction: inferDirection(
          item,
          sender,
          context.participantName,
          context.selfName,
          context.listRect
        ),
        sender_name: sender || null,
        sender_linkedin_url: null,
        text,
        sent_at: sentAt,
      });
    }
    return messages;
  }

  function threadMessageKey(message) {
    if (message.external_id) return `id:${message.external_id}`;
    return [
      'fp',
      message.direction || '',
      message.sent_at || '',
      message.sender_name || '',
      message.text || '',
    ].join('|');
  }

  function buildThreadPayload(context, messages) {
    const latest = messages
      .map((message) => message.sent_at)
      .filter(Boolean)
      .sort()
      .pop();
    return {
      thread_key: context.threadId ? `thread:${context.threadId}` : null,
      thread_url: context.threadId
        ? `https://www.linkedin.com/messaging/thread/${context.threadId}/`
        : window.location.href,
      participant_name: context.participantName,
      participant_linkedin_url: context.participantUrl,
      connection_degree: context.degree,
      unread_count: 0,
      last_message_at: latest || null,
      messages,
    };
  }

  function parseThread() {
    const context = threadContext();
    return buildThreadPayload(context, extractThreadMessages(context));
  }

  function isScrollableMessageContainer(element) {
    if (!element) return false;
    const style = window.getComputedStyle(element);
    if (!/(auto|scroll|overlay)/i.test(`${style.overflowY} ${style.overflow}`)) return false;
    return element.scrollHeight > element.clientHeight + 4;
  }

  function findMessageScrollContainer() {
    const explicitSelectors = [
      '.msg-s-message-list-container',
      '.msg-s-message-list',
      '.msg-overlay-conversation-bubble .msg-s-message-list-container',
      '.msg-overlay-conversation-bubble .msg-s-message-list',
    ];
    for (const selector of explicitSelectors) {
      for (const element of document.querySelectorAll(selector)) {
        if (!isVisible(element)) continue;
        if (element.scrollHeight > element.clientHeight + 4) return element;
      }
    }
    const firstItem = messageItems()[0];
    let node = firstItem?.parentElement;
    while (node && node !== document.body) {
      if (isScrollableMessageContainer(node)) return node;
      node = node.parentElement;
    }
    return null;
  }

  function findLoadOlderMessagesButton() {
    return findButton(LOAD_OLDER_MESSAGE_PATTERNS, document);
  }

  async function parseThreadWithHistory() {
    const context = threadContext();
    const startedAt = Date.now();
    const allMessages = new Map();
    const addMessages = (messages) => {
      for (const message of messages) {
        const key = threadMessageKey(message);
        if (!allMessages.has(key)) allMessages.set(key, message);
      }
    };
    await waitFor(() => messageItems().length > 0, 5000);
    addMessages(extractThreadMessages(context));

    let rounds = 0;
    while (
      rounds < THREAD_HISTORY_MAX_ROUNDS &&
      allMessages.size < THREAD_HISTORY_MAX_MESSAGES &&
      Date.now() - startedAt < THREAD_HISTORY_TIMEOUT_MS
    ) {
      const beforeMessages = extractThreadMessages(context);
      const beforeFirst = beforeMessages[0] ? threadMessageKey(beforeMessages[0]) : null;
      const beforeLast = beforeMessages.length
        ? threadMessageKey(beforeMessages[beforeMessages.length - 1])
        : null;
      const beforeCount = beforeMessages.length;
      const loadMore = findLoadOlderMessagesButton();
      const container = findMessageScrollContainer();
      if (!loadMore && !container) break;
      const beforeHeight = container?.scrollHeight || 0;
      if (loadMore) {
        loadMore.click();
      } else if (container) {
        container.scrollTop = 0;
        container.dispatchEvent(new Event('scroll', { bubbles: true }));
      }

      const waitStarted = Date.now();
      let changed = false;
      while (
        Date.now() - waitStarted < THREAD_HISTORY_WAIT_MS &&
        Date.now() - startedAt < THREAD_HISTORY_TIMEOUT_MS
      ) {
        await sleep(250);
        const nowMessages = extractThreadMessages(context);
        addMessages(nowMessages);
        const nowFirst = nowMessages[0] ? threadMessageKey(nowMessages[0]) : null;
        const nowLast = nowMessages.length
          ? threadMessageKey(nowMessages[nowMessages.length - 1])
          : null;
        const heightChanged = Boolean(
          container && container.scrollHeight > beforeHeight + 20
        );
        const buttonChanged = Boolean(findLoadOlderMessagesButton()) !== Boolean(loadMore);
        if (
          nowMessages.length > beforeCount ||
          nowFirst !== beforeFirst ||
          nowLast !== beforeLast ||
          heightChanged ||
          buttonChanged
        ) {
          changed = true;
          break;
        }
      }
      rounds += 1;
      if (!changed) break;
      await sleep(300);
    }

    addMessages(extractThreadMessages(context));
    const messages = Array.from(allMessages.values());
    if (messages.length && messages.every((message) => message.sent_at)) {
      messages.sort((left, right) => String(left.sent_at).localeCompare(String(right.sent_at)));
    }
    return buildThreadPayload(context, messages);
  }

  function findButton(patterns, root = document) {
    const elements = Array.from(
      root.querySelectorAll(
        'button, a[role="button"], a.button, a.artdeco-button, div[role="button"]'
      )
    );
    for (const element of elements) {
      if (!isVisible(element) || element.disabled) continue;
      const labels = [
        element.getAttribute('aria-label') || '',
        element.getAttribute('title') || '',
        textOf(element),
      ];
      for (const label of labels) {
        if (!label) continue;
        for (const pattern of patterns) {
          if (pattern.test(label)) return element;
        }
      }
    }
    return null;
  }

  function findHeaderActionButton(patterns) {
    const header = findHeaderRoot();
    return findButton(patterns, header) || null;
  }

  async function waitFor(fn, timeoutMs = 12000, intervalMs = 250) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const value = fn();
      if (value) return value;
      await sleep(intervalMs);
    }
    return null;
  }

  function findComposer() {
    const candidates = Array.from(
      document.querySelectorAll(
        'div.msg-form__contenteditable[contenteditable="true"], [contenteditable="true"][role="textbox"], .msg-form__contenteditable'
      )
    ).filter((element) => isVisible(element));
    return candidates[0] || null;
  }

  function findSendButton(composer) {
    const form = composer.closest('form');
    const root = form || document;
    return findButton(SEND_BUTTON_PATTERNS, root);
  }

  function setComposerText(composer, text) {
    composer.focus();
    try {
      document.execCommand('selectAll', false, null);
      document.execCommand('delete', false, null);
      document.execCommand('insertText', false, text);
    } catch {
      composer.textContent = text;
    }
    composer.dispatchEvent(
      new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text })
    );
    composer.dispatchEvent(new Event('change', { bubbles: true }));
  }

  async function sendComposerMessage(text) {
    const composer = await waitFor(() => findComposer(), 8000);
    if (!composer) return { ok: false, status: 'failed', detail: 'Campo de mensagem não encontrado.' };
    setComposerText(composer, text);
    await sleep(400);
    const sendButton = await waitFor(
      () => {
        const button = findSendButton(composer);
        return button && !button.disabled ? button : null;
      },
      5000
    );
    if (!sendButton) {
      return { ok: false, status: 'failed', detail: 'Botão de enviar não encontrado ou desabilitado.' };
    }
    sendButton.click();
    await waitFor(() => !textOf(findComposer()), 6000, 300);
    await sleep(800);
    const headerRoot = findHeaderRoot();
    return {
      ok: true,
      status: 'done',
      sent_at: new Date().toISOString(),
      external_message_id: null,
      connection_degree: headerRoot ? readDegree(headerRoot) : null,
    };
  }

  function findInviteModal() {
    return (
      document.querySelector('[role="dialog"] .artdeco-modal__content') ||
      document.querySelector('.artdeco-modal__content') ||
      document.querySelector('[role="dialog"]') ||
      document.querySelector('.send-invite__content')
    );
  }

  async function executeInvite(action) {
    const degree = readDegree(document);
    if (degree === '1st') {
      return { ok: false, status: 'blocked', detail: 'Perfil já é conexão de 1º grau.', connection_degree: degree };
    }
    const note = (action.payload?.note || '').trim();
    let connect = findButton(CONNECT_BUTTON_PATTERNS);
    if (!connect) {
      const pendingText = document.body.innerText || '';
      if (PENDING_PATTERNS.some((pattern) => pattern.test(pendingText))) {
        return { ok: false, status: 'failed', detail: 'Convite já está pendente.', connection_degree: degree };
      }
      const more = findButton([/more actions/i, /mais ações/i, /^more$/i]);
      if (more) {
        more.click();
        await sleep(500);
        connect = findButton(CONNECT_BUTTON_PATTERNS);
      }
    }
    if (!connect) {
      return { ok: false, status: 'failed', detail: 'Botão de conectar não encontrado.', connection_degree: degree };
    }
    connect.click();
    await sleep(900);
    const modal = findInviteModal();
    if (!modal) {
      await sleep(900);
      const profileScope =
        document.querySelector('.pv-text-details__left-panel, .ph5.pb5') ||
        document.querySelector('main') ||
        document.body;
      const bodyText = (profileScope.innerText || '').slice(0, 2000);
      if (PENDING_PATTERNS.some((pattern) => pattern.test(bodyText))) {
        return {
          ok: true,
          status: 'done',
          sent_at: new Date().toISOString(),
          connection_degree: readDegree(document),
        };
      }
      if (note) {
        return {
          ok: false,
          status: 'failed',
          detail: 'Janela de convite com nota não encontrada.',
        };
      }
      return {
        ok: false,
        status: 'failed',
        detail: 'Não foi possível confirmar o envio do convite.',
      };
    }
    if (note) {
      const addNote = findButton(ADD_NOTE_PATTERNS, modal);
      if (addNote) {
        addNote.click();
        await sleep(400);
      }
      const textarea = await waitFor(
        () =>
          modal.querySelector('textarea') ||
          modal.querySelector('[contenteditable="true"]'),
        4000
      );
      if (!textarea) {
        return { ok: false, status: 'failed', detail: 'Campo de nota do convite não encontrado.' };
      }
      textarea.focus();
      const setter =
        textarea.tagName === 'TEXTAREA'
          ? Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set
          : null;
      if (setter && textarea.tagName === 'TEXTAREA') {
        setter.call(textarea, note);
      } else {
        textarea.textContent = note;
      }
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
      textarea.dispatchEvent(new Event('change', { bubbles: true }));
      await sleep(300);
      const send = findButton(SEND_BUTTON_PATTERNS, modal);
      if (!send) {
        return { ok: false, status: 'failed', detail: 'Botão de enviar convite não encontrado.' };
      }
      send.click();
    } else {
      const sendWithoutNote =
        findButton(SEND_WITHOUT_NOTE_PATTERNS, modal) ||
        findButton(SEND_BUTTON_PATTERNS, modal);
      if (!sendWithoutNote) {
        return { ok: false, status: 'failed', detail: 'Botão de enviar convite não encontrado.' };
      }
      sendWithoutNote.click();
    }
    await sleep(1200);
    return {
      ok: true,
      status: 'done',
      sent_at: new Date().toISOString(),
      connection_degree: readDegree(document),
    };
  }

  async function executeMessage(action) {
    const text = (action.payload?.message || '').trim();
    if (!text) return { ok: false, status: 'failed', detail: 'Mensagem vazia.' };
    const threadId = getThreadId();
    const isMessagingPage = window.location.pathname.startsWith('/messaging');
    const onThreadPage = Boolean(threadId);
    if (onThreadPage || isMessagingPage) {
      if (!onThreadPage && action.payload?.thread_url) {
        return { ok: true, stage: 'navigate', url: action.payload.thread_url };
      }
      const headerRoot = findHeaderRoot();
      const threadDegree = headerRoot ? readDegree(headerRoot) : null;
      if (threadDegree && threadDegree !== '1st') {
        return {
          ok: false,
          status: 'blocked',
          detail: 'Envio bloqueado: a conversa não é com uma conexão de 1º grau.',
          connection_degree: threadDegree,
        };
      }
      const composer = findComposer();
      if (composer) {
        const result = await sendComposerMessage(text);
        if (result.ok) {
          result.stage = 'done';
          result.thread_url = threadId
            ? `https://www.linkedin.com/messaging/thread/${threadId}/`
            : null;
          result.thread_key = threadId ? `thread:${threadId}` : null;
        }
        return result;
      }
      return {
        ok: false,
        status: 'failed',
        detail: 'Campo de mensagem não encontrado. Abra a conversa no LinkedIn e tente novamente.',
      };
    }
    // Profile page: verify the connection degree before opening the composer.
    const degree = readDegree(document);
    if (degree !== '1st') {
      return {
        ok: false,
        status: 'blocked',
        detail: 'Envio bloqueado: o perfil não está confirmado como conexão de 1º grau.',
        connection_degree: degree,
      };
    }
    const messageControl = findButton(MESSAGE_BUTTON_PATTERNS);
    if (!messageControl) {
      return { ok: false, status: 'failed', detail: 'Botão de mensagem não encontrado no perfil.', connection_degree: degree };
    }
    const href = messageControl.getAttribute('href');
    if (href) {
      return { ok: true, stage: 'navigate', url: new URL(href, window.location.origin).href };
    }
    messageControl.click();
    const composer = await waitFor(() => findComposer(), 5000);
    if (composer) {
      const result = await sendComposerMessage(text);
      if (result.ok) result.stage = 'done';
      return result;
    }
    return { ok: true, stage: 'clicked', connection_degree: degree };
  }

  async function executeVerify() {
    const degree = readDegree(document);
    if (!degree) {
      return { ok: false, status: 'failed', detail: 'Grau de conexão não identificado no perfil.' };
    }
    return { ok: true, status: 'done', connection_degree: degree, sent_at: new Date().toISOString() };
  }

  async function executeAction(action) {
    if (window.location.pathname.startsWith('/login') || window.location.pathname.startsWith('/authwall')) {
      return { ok: false, status: 'failed', detail: 'Sessão do LinkedIn não autenticada.' };
    }
    if (action.action_type === 'verify') return executeVerify(action);
    if (action.action_type === 'invite') return executeInvite(action);
    if (action.action_type === 'message') return executeMessage(action);
    return { ok: false, status: 'failed', detail: `Tipo de ação desconhecido: ${action.action_type}` };
  }

  function findContactInfoTrigger() {
    const direct = document.querySelector('a[href*="/overlay/contact-info/"]');
    if (direct && isVisible(direct)) return direct;
    const patterns = [
      /dados de contato/i,
      /contact info/i,
      /informações de contato/i,
      /contact details/i,
    ];
    const elements = Array.from(
      document.querySelectorAll('a, button, [role="button"], [role="menuitem"]')
    );
    for (const element of elements) {
      if (!isVisible(element) || element.disabled) continue;
      const labels = [
        element.getAttribute('aria-label') || '',
        element.getAttribute('title') || '',
        textOf(element),
      ];
      for (const label of labels) {
        if (!label) continue;
        if (patterns.some((pattern) => pattern.test(label))) return element;
      }
    }
    return null;
  }

  async function openContactInfoTrigger() {
    let trigger = findContactInfoTrigger();
    if (trigger) return trigger;
    const morePatterns = [/more actions/i, /mais ações/i, /^more$/i, /^mais$/i, /^mais opções$/i];
    const more = findButton(morePatterns) || document.querySelector(
      'button[aria-label*="More actions"], button[aria-label*="Mais ações"], button[aria-label*="More"], button[aria-label*="Mais"]'
    );
    if (more && isVisible(more) && !more.disabled) {
      more.click();
      await sleep(700);
      trigger = findContactInfoTrigger();
    }
    return trigger;
  }

  function findContactInfoModal() {
    const dialogs = Array.from(
      document.querySelectorAll('[role="dialog"], .artdeco-modal, .pv-contact-info')
    ).filter((element) => isVisible(element));
    return (
      dialogs.find((element) =>
        /contato|contact|e-mail|email|telefone|phone|site|website|endereço|address/i.test(
          textOf(element)
        )
      ) || null
    );
  }

  function isContactOverlayPath() {
    return /\/overlay\/contact-info\/?/.test(window.location.pathname);
  }

  function contactOverlayRoot() {
    return findContactInfoModal() || document.querySelector('main') || document.body;
  }

  function contactRootHasData(root) {
    if (!root) return false;
    const extracted = extractContactInfo(root);
    return Boolean(
      extracted.emails.length ||
        extracted.phones.length ||
        extracted.websites.length ||
        extracted.address
    );
  }

  function escapeRegExp(value) {
    return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  function extractProfileCity() {
    const selectors = [
      '.pv-text-details__left-panel .text-body-small.inline.t-black--light.break-words',
      '.pv-text-details__left-panel .text-body-small',
      '[data-view-name="profile-top-card"] .text-body-small',
      '.pv-top-card--list .text-body-small',
      'main .text-body-small.inline',
    ];
    for (const selector of selectors) {
      for (const element of document.querySelectorAll(selector)) {
        if (!isVisible(element)) continue;
        const value = textOf(element);
        if (!value || value.length > 120) continue;
        if (/^(\d+\s+)?(connections?|conexões|seguidores|followers|contatos)/i.test(value)) continue;
        if (/^(seguir|follow|conectar|connect|mensagem|message)$/i.test(value)) continue;
        return value;
      }
    }
    return null;
  }

  function extractProfileTitleCompany() {
    const headlineSelectors = [
      '.pv-text-details__left-panel .text-body-medium',
      '.text-body-medium.break-words',
      'main .text-body-medium',
    ];
    let headline = '';
    for (const selector of headlineSelectors) {
      const node = document.querySelector(selector);
      if (node && isVisible(node)) {
        headline = textOf(node);
        if (headline) break;
      }
    }
    let title = null;
    let company = null;
    const experienceRoot = document.querySelector(
      '#experience, section[data-section="experience"], [data-view-name="profile-experience"], .experience-section'
    );
    if (experienceRoot) {
      const items = Array.from(
        experienceRoot.querySelectorAll('li.artdeco-list__item, li, [class*="experience-item"]')
      ).filter(isVisible);
      const datePattern =
        /^(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|january|february|march|april|may|june|july|august|september|october|november|december|ene|abr|may|ago|sept|oct|dic|\d{4}|há|hace|presente|current|tempo integral|full-time)/i;
      for (const item of items) {
        const bold = item.querySelector('.t-bold, strong');
        const titleCandidate = bold ? textOf(bold) : null;
        if (!titleCandidate || titleCandidate.length > 160) continue;
        let companyCandidate = null;
        for (const normal of item.querySelectorAll('.t-normal')) {
          const text = textOf(normal);
          if (!text || text.length > 120 || datePattern.test(text)) continue;
          companyCandidate = text.split(/\s+[·|]\s+/)[0].trim();
          if (companyCandidate) break;
        }
        if (titleCandidate && companyCandidate) {
          title = titleCandidate;
          company = companyCandidate;
          break;
        }
        if (titleCandidate && !title) title = titleCandidate;
      }
    }
    if (headline) {
      const parts = headline
        .split(/\s+(?:·|\||•|—|–)\s+|\s+(?:na|no|em|at)\s+/i)
        .map((part) => part.trim())
        .filter(Boolean);
      if (!title && parts.length) title = parts[0];
      if (!company && parts.length > 1) company = parts.slice(1).join(' ').trim();
    }
    if (company) {
      company = company.replace(/\s+[·|]\s+.*$/, '').trim() || null;
    }
    return {
      title: title ? title.slice(0, 200) : null,
      company: company ? company.slice(0, 255) : null,
    };
  }

  function extractLabeledValue(root, pattern) {
    const labels = Array.from(
      root.querySelectorAll('h2, h3, h4, dt, span, div, p, strong, label')
    ).filter((element) => {
      const text = textOf(element);
      return text && text.length <= 60 && pattern.test(text) && isVisible(element);
    });
    const ignored = /^(dados de contato|contact info|informações de contato)$/i;
    for (const label of labels) {
      const labelText = textOf(label);
      if (!labelText || ignored.test(labelText)) continue;
      const containers = [
        label.nextElementSibling,
        label.parentElement,
        label.parentElement?.parentElement,
      ].filter(Boolean);
      for (const container of containers) {
        if (container === label) continue;
        let value = textOf(container);
        if (!value || value === labelText) continue;
        value = value
          .replace(new RegExp('^' + escapeRegExp(labelText) + '\\s*:?\\s*', 'i'), '')
          .trim();
        if (
          value &&
          value.length <= 120 &&
          value !== labelText &&
          !pattern.test(value) &&
          !/^(dados de contato|contact info)$/i.test(value)
        ) {
          return value;
        }
      }
    }
    return null;
  }

  function parseLinkedInDate(raw) {
    if (!raw) return null;
    const months = {
      jan: 1, feb: 2, fev: 2, mar: 3, apr: 4, abr: 4, may: 5, mai: 5,
      jun: 6, jul: 7, aug: 8, ago: 8, sep: 9, sept: 9, set: 9,
      oct: 10, out: 10, nov: 11, dec: 12, dez: 12, dic: 12, ene: 1,
    };
    const normalized = String(raw)
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase();
    let day;
    let monthName;
    let year;
    let match = normalized.match(/(\d{1,2})\s+(?:de\s+)?([a-z]+)\.?\s+(?:de\s+)?(\d{4})/);
    if (match) {
      day = Number(match[1]);
      monthName = match[2];
      year = Number(match[3]);
    } else {
      match = normalized.match(/([a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})/);
      if (!match) return null;
      monthName = match[1];
      day = Number(match[2]);
      year = Number(match[3]);
    }
    const month = months[monthName] || months[monthName.slice(0, 3)];
    if (!month || !day || !year) return null;
    return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
  }

  function extractContactInfo(modal) {
    const emails = new Set();
    const phones = new Set();
    const websites = new Set();
    for (const anchor of modal.querySelectorAll('a[href]')) {
      const href = anchor.getAttribute('href') || '';
      if (/^mailto:/i.test(href)) {
        const value = decodeURIComponent(href.slice(7)).split('?')[0].trim();
        if (value.includes('@')) emails.add(value);
      } else if (/^tel:/i.test(href)) {
        const value = decodeURIComponent(href.slice(4)).trim();
        if (value) phones.add(value);
      } else if (/^https?:\/\//i.test(href)) {
        try {
          const url = new URL(href, window.location.origin);
          if (!/(^|\.)linkedin\.com$/i.test(url.hostname)) websites.add(url.href);
          for (const key of ['url', 'redirect']) {
            const target = url.searchParams.get(key);
            if (target && /^https?:\/\//i.test(target)) {
              const targetUrl = new URL(target);
              if (!/(^|\.)linkedin\.com$/i.test(targetUrl.hostname)) {
                websites.add(targetUrl.href);
              }
            }
          }
        } catch {
          /* ignore malformed URLs */
        }
      }
    }
    const modalText = `${modal.innerText || ''}\n${modal.textContent || ''}`;
    const emailMatches = modalText.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) || [];
    for (const email of emailMatches) emails.add(email.trim());
    const phoneLinkTexts = Array.from(modal.querySelectorAll('a[href^="tel:"]')).map(
      (anchor) => textOf(anchor)
    );
    for (const phone of phoneLinkTexts) if (phone) phones.add(phone);
    for (const element of modal.querySelectorAll('input, textarea, [aria-label], [title], [data-email], [data-phone]')) {
      const values = [
        element.value || '',
        element.getAttribute('value') || '',
        element.getAttribute('aria-label') || '',
        element.getAttribute('title') || '',
        element.getAttribute('data-email') || '',
        element.getAttribute('data-phone') || '',
      ];
      for (const raw of values) {
        const value = String(raw || '').trim();
        if (!value) continue;
        const foundEmails = value.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) || [];
        for (const email of foundEmails) emails.add(email.trim());
        if (/^\+?[\d\s().-]{8,}$/.test(value)) {
          const phoneMatch = value.match(/(?:\+?\d[\d\s().-]{7,}\d)/);
          if (phoneMatch) phones.add(phoneMatch[0].trim());
        }
      }
    }
    if (!phones.size) {
      const phoneLabelPattern = /^(telefone|phone|celular|mobile)$/i;
      const candidates = Array.from(
        modal.querySelectorAll('h2, h3, h4, dt, span, div, p, strong, label')
      ).filter((element) => isVisible(element) && phoneLabelPattern.test(textOf(element)));
      for (const phoneLabel of candidates) {
        const containers = [
          phoneLabel.parentElement,
          phoneLabel.parentElement?.parentElement,
          phoneLabel.nextElementSibling,
        ].filter(Boolean);
        for (const container of containers) {
          const value = textOf(container).replace(
            /^(telefone|phone|celular|mobile)\s*:?\s*/i,
            ''
          );
          const match = value.match(/(?:\+?\d[\d\s().-]{7,}\d)/);
          if (match) {
            phones.add(match[0].trim());
            break;
          }
        }
        if (phones.size) break;
      }
    }
    if (!emails.size) {
      const emailLabelPattern = /^(e-mail|email|correio eletrônico)$/i;
      const labels = Array.from(
        modal.querySelectorAll('h2, h3, h4, dt, span, div, p, strong, label')
      ).filter((element) => isVisible(element) && emailLabelPattern.test(textOf(element)));
      for (const emailLabel of labels) {
        const container = emailLabel.parentElement;
        if (!container) continue;
        const found = textOf(container).match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/i);
        if (found) {
          emails.add(found[0].trim());
          break;
        }
      }
    }

    let address = null;
    const addressSelectors = [
      '[class*="contact-info__address"]',
      '[class*="pv-contact-info__contact-type--address"]',
      '[data-test-id*="address"]',
    ];
    const addressElement = queryFirst(modal, addressSelectors);
    if (addressElement) {
      address = textOf(addressElement) || null;
    }
    if (!address) {
      const label = Array.from(modal.querySelectorAll('h2, h3, h4, dt, span, div')).find(
        (element) => /^(endereço|address)$/i.test(textOf(element)) && element.children.length === 0
      );
      const container = label?.parentElement;
      if (container) {
        const value = textOf(container).replace(/^(endereço|address)\s*:?\s*/i, '');
        if (value && value.length <= 500 && !/^(endereço|address)$/i.test(value)) {
          address = value;
        }
      }
    }
    const aniversarioRaw = extractLabeledValue(
      modal,
      /^(aniversário|aniversario|birthday|cumpleaños)$/i
    );
    const connectedRaw = extractLabeledValue(
      modal,
      /^(conexão desde|conexao desde|connected|conectado em|conexión desde|conexion desde)$/i
    );
    const aniversario = aniversarioRaw ? aniversarioRaw.replace(/[.;]+$/, '').trim() : null;
    const linkedin_connected_at = connectedRaw
      ? parseLinkedInDate(connectedRaw) || connectedRaw
      : null;
    return {
      emails: Array.from(emails),
      phones: Array.from(phones),
      websites: Array.from(websites),
      address,
      aniversario,
      linkedin_connected_at,
      connected_raw: connectedRaw,
    };
  }

  async function closeContactInfoModal(modal) {
    const closeButton =
      modal.querySelector(
        'button[aria-label*="Fechar"], button[aria-label*="Dismiss"], button[aria-label*="Close"], .artdeco-modal__dismiss'
      ) || modal.querySelector('button');
    if (closeButton) {
      closeButton.click();
    } else {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    }
    await sleep(250);
  }

  async function captureContactInfo() {
    if (!window.location.pathname.startsWith('/in/')) {
      return {
        ok: false,
        status: 'failed',
        detail: 'Abra um perfil do LinkedIn (/in/...) na aba ativa antes de capturar.',
      };
    }
    const profileUrl = canonicalProfileUrl(window.location.href);
    if (!profileUrl) {
      return { ok: false, status: 'failed', detail: 'URL do perfil do LinkedIn inválida.' };
    }
    let degree = readDegree(document);
    if (!degree && !isContactOverlayPath()) {
      const hasConnect = Boolean(findButton(CONNECT_BUTTON_PATTERNS));
      const hasMessage = Boolean(findButton(MESSAGE_BUTTON_PATTERNS));
      if (hasConnect && !hasMessage) degree = '2nd';
    }
    if (degree && degree !== '1st') {
      const degreeLabel = degree === '2nd' ? '2º' : '3º+';
      return {
        ok: true,
        status: 'done',
        skipped: true,
        connection_degree: degree,
        profile_url: profileUrl,
        name: cleanProfileName(textOf(document.querySelector('main h1, h1'))) || null,
        headline: null,
        title: null,
        company: null,
        city: null,
        emails: [],
        phones: [],
        websites: [],
        address: null,
        aniversario: null,
        linkedin_connected_at: null,
        detail: `Perfil de ${degreeLabel} grau; captura ignorada (somente 1º grau).`,
      };
    }
    const isOverlayPage = isContactOverlayPath();
    let modal = null;
    let openedByUs = false;
    if (isOverlayPage) {
      const overlayRoot = await waitFor(() => {
        const root = contactOverlayRoot();
        if (!root) return null;
        const text = textOf(root);
        if (text.length < 20) return null;
        if (contactRootHasData(root)) return root;
        if (/dados de contato|contact info/i.test(text) && text.length > 80) return root;
        return null;
      }, 8000);
      modal = overlayRoot || contactOverlayRoot();
    } else {
      const trigger = await openContactInfoTrigger();
      if (!trigger) {
        return {
          ok: false,
          status: 'failed',
          detail:
            'Não encontrei o botão "Dados de contato" neste perfil. Abra manualmente a janela Dados de contato ou acesse a URL /overlay/contact-info/ e tente novamente.',
        };
      }
      trigger.click();
      openedByUs = true;
      modal = await waitFor(() => {
        const candidate = findContactInfoModal();
        if (candidate) return candidate;
        if (isContactOverlayPath()) {
          const root = contactOverlayRoot();
          if (root && (contactRootHasData(root) || /dados de contato|contact info/i.test(textOf(root)))) {
            return root;
          }
        }
        return null;
      }, 10000);
      if (!modal) {
        return {
          ok: false,
          status: 'failed',
          detail:
            'A janela de Dados de contato não abriu neste perfil. Se a página mudou para /overlay/contact-info/, aguarde carregar e tente novamente.',
        };
      }
    }
    if (!modal) {
      return { ok: false, status: 'failed', detail: 'Conteúdo de Dados de contato não encontrado.' };
    }
    await sleep(450);
    const contact = extractContactInfo(modal);
    if (
      !contact.emails.length ||
      !contact.phones.length ||
      !contact.aniversario ||
      !contact.linkedin_connected_at
    ) {
      const extra = extractContactInfo(document.body);
      if (!contact.emails.length && extra.emails.length) {
        contact.emails = extra.emails;
      }
      if (!contact.phones.length && extra.phones.length) {
        contact.phones = extra.phones;
      }
      if (!contact.aniversario && extra.aniversario) {
        contact.aniversario = extra.aniversario;
      }
      if (!contact.linkedin_connected_at && extra.linkedin_connected_at) {
        contact.linkedin_connected_at = extra.linkedin_connected_at;
      }
    }
    if (openedByUs) await closeContactInfoModal(modal);
    const name = cleanProfileName(textOf(document.querySelector('main h1, h1'))) || null;
    const cleanHeadline = textOf(
      document.querySelector(
        '.pv-text-details__left-panel .text-body-medium, .text-body-medium.break-words, main .text-body-medium'
      )
    );
    const identity = extractProfileTitleCompany();
    return {
      ok: true,
      status: 'done',
      profile_url: profileUrl,
      name,
      headline: cleanHeadline || null,
      title: identity.title,
      company: identity.company,
      city: extractProfileCity(),
      connection_degree: degree || null,
      ...contact,
    };
  }

  function extractThreadLinks(max = 25) {
    const seen = new Set();
    const links = [];
    const threadAnchors = document.querySelectorAll('a[href*="/messaging/thread/"]');
    for (const anchor of threadAnchors) {
      try {
        const url = new URL(anchor.href, window.location.origin);
        const clean = `${url.origin}${url.pathname}`;
        if (seen.has(clean)) continue;
        seen.add(clean);
        links.push(clean);
      } catch {
        /* ignore malformed anchors */
      }
      if (links.length >= max) break;
    }
    return {
      links,
      debug: {
        path: window.location.pathname,
        title: document.title,
        threadAnchors: threadAnchors.length,
        messagingAnchors: document.querySelectorAll('a[href*="/messaging/"]').length,
      },
    };
  }

  function threadUrlFromAnchor(anchor) {
    if (!anchor) return null;
    try {
      const url = new URL(anchor.href, window.location.origin);
      const match = url.pathname.match(/^\/messaging\/thread\/([^/]+)\/?$/);
      if (!match) return null;
      const threadId = decodeURIComponent(match[1] || '').trim();
      if (!threadId || /^(new|create|compose)$/i.test(threadId)) return null;
      return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
    } catch {
      return null;
    }
  }

  function threadUrlsInNode(node) {
    const urls = new Set();
    if (!node) return urls;
    for (const anchor of node.querySelectorAll('a[href*="/messaging/thread/"]')) {
      const url = threadUrlFromAnchor(anchor);
      if (url) urls.add(url);
    }
    return urls;
  }

  function conversationRowForAnchor(anchor, targetUrl) {
    const initial = anchor.closest(
      'li, [role="listitem"], [class*="conversation-listitem"], [class*="conversation-card"]'
    );
    if (initial && threadUrlsInNode(initial).size === 1) return initial;
    let node = anchor.parentElement;
    let depth = 0;
    while (node && node !== document.body && depth < 7) {
      const urls = threadUrlsInNode(node);
      if (urls.size === 1 && urls.has(targetUrl)) return node;
      node = node.parentElement;
      depth += 1;
    }
    return initial || anchor.parentElement;
  }

  function conversationUnreadSignal(anchor, row) {
    const scope = row || anchor.parentElement;
    if (!scope) return { unread: false, unread_count: 0 };
    const attrs = [
      scope.className?.toString?.() || '',
      anchor.className?.toString?.() || '',
      scope.getAttribute?.('aria-label') || '',
      anchor.getAttribute?.('aria-label') || '',
      scope.getAttribute?.('data-unread') || '',
      anchor.getAttribute?.('data-unread') || '',
      scope.getAttribute?.('data-test-id') || '',
      anchor.getAttribute?.('data-test-id') || '',
    ].join(' ');
    if (UNREAD_PATTERN.test(attrs)) {
      const countMatch = attrs.match(/(\d+)\s*(?:unread|não lidas?|nao lidas?|no leídas?|sin leer)/i);
      return {
        unread: true,
        unread_count: countMatch ? Math.max(1, Number(countMatch[1]) || 1) : 1,
      };
    }
    const badgeNodes = scope.querySelectorAll(
      '[class*="unread"], [data-test-id*="unread"], .notification-badge, [aria-label*="unread" i], [aria-label*="não lida" i], [aria-label*="nao lida" i]'
    );
    for (const node of badgeNodes) {
      if (!isVisible(node)) continue;
      const label = [
        node.className?.toString?.() || '',
        node.getAttribute?.('aria-label') || '',
        textOf(node),
      ].join(' ');
      if (!UNREAD_PATTERN.test(label) && !/notification-badge/i.test(node.className?.toString?.() || '')) {
        continue;
      }
      const text = textOf(node);
      const match = text.match(/\d+/) || label.match(/(\d+)\s*(?:unread|não lidas?|nao lidas?|no leídas?|sin leer)/i);
      return {
        unread: true,
        unread_count: match ? Math.max(1, Number(match[0].match(/\d+/)?.[0]) || 1) : 1,
      };
    }
    return { unread: false, unread_count: 0 };
  }

  function extractConversationEntriesFromDom() {
    const entries = new Map();
    for (const anchor of document.querySelectorAll('a[href*="/messaging/thread/"]')) {
      const url = threadUrlFromAnchor(anchor);
      if (!url) continue;
      const row = conversationRowForAnchor(anchor, url);
      const signal = conversationUnreadSignal(anchor, row);
      const existing = entries.get(url);
      if (!existing) {
        entries.set(url, {
          url,
          unread: signal.unread,
          unread_count: signal.unread_count || 0,
        });
      } else {
        existing.unread = existing.unread || signal.unread;
        existing.unread_count = Math.max(existing.unread_count || 0, signal.unread_count || 0);
      }
    }
    return entries;
  }

  function findConversationListScrollContainer() {
    const anchors = Array.from(document.querySelectorAll('a[href*="/messaging/thread/"]')).filter(
      (anchor) => Boolean(threadUrlFromAnchor(anchor))
    );
    const candidates = new Map();
    for (const anchor of anchors) {
      let node = anchor.parentElement;
      let depth = 0;
      while (node && node !== document.body && depth < 15) {
        if (isScrollableMessageContainer(node)) {
          const count = node.querySelectorAll('a[href*="/messaging/thread/"]').length;
          if (count > 0 && !candidates.has(node)) {
            candidates.set(node, { count, depth });
          }
        }
        node = node.parentElement;
        depth += 1;
      }
    }
    let best = null;
    for (const [element, info] of candidates.entries()) {
      if (
        !best ||
        info.count > best.info.count ||
        (info.count === best.info.count && info.depth > best.info.depth)
      ) {
        best = { element, info };
      }
    }
    if (best) return best.element;
    const rowSelectors = [
      'li.msg-conversation-listitem',
      '[class*="msg-conversation-listitem"]',
      '[class*="msg-conversation-card"]',
    ];
    for (const selector of rowSelectors) {
      const row = Array.from(document.querySelectorAll(selector)).find((element) =>
        isVisible(element)
      );
      if (!row) continue;
      let node = row.parentElement;
      let depth = 0;
      while (node && node !== document.body && depth < 15) {
        if (
          isScrollableMessageContainer(node) &&
          node.querySelectorAll(
            'li.msg-conversation-listitem, [class*="msg-conversation-listitem"], a[href*="/messaging/thread/"]'
          ).length > 0
        ) {
          return node;
        }
        node = node.parentElement;
        depth += 1;
      }
    }
    const explicitSelectors = [
      '.msg-conversations-container__conversations-list',
      '.msg-conversations-container__conversations-list-wrapper',
      '.msg-conversation-list',
      'ul.msg-conversation-list',
      '.msg-conversations-container',
    ];
    for (const selector of explicitSelectors) {
      for (const element of document.querySelectorAll(selector)) {
        if (!isVisible(element)) continue;
        if (
          /(auto|scroll|overlay)/i.test(
            `${window.getComputedStyle(element).overflowY} ${window.getComputedStyle(element).overflow}`
          ) &&
          element.querySelectorAll(
            'li.msg-conversation-listitem, [class*="msg-conversation-listitem"], a[href*="/messaging/thread/"]'
          ).length > 0
        ) {
          return element;
        }
      }
    }
    return null;
  }

  const apiCaptured = {
    conversations: new Map(),
    meta: {
      seenRequests: 0,
      responses: 0,
      ok: false,
      error: null,
      updatedAt: null,
    },
  };

  function normalizeApiThreadUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value, window.location.origin);
      if (url.protocol !== 'https:') return null;
      if (url.hostname !== 'www.linkedin.com' && url.hostname !== 'linkedin.com') return null;
      const match = url.pathname.match(/^\/messaging\/thread\/([^/]+)\/?$/);
      if (!match) return null;
      const threadId = decodeURIComponent(match[1] || '').trim();
      if (!threadId || /^(new|create|compose)$/i.test(threadId)) return null;
      return `https://www.linkedin.com${url.pathname.replace(/\/+$/, '')}`;
    } catch {
      return null;
    }
  }

  function mergeApiCapturedState(state) {
    if (!state || typeof state !== 'object') return apiCaptured.conversations.size;
    if (Array.isArray(state.conversations)) {
      for (const raw of state.conversations) {
        if (!raw || typeof raw !== 'object') continue;
        const url = normalizeApiThreadUrl(raw.url);
        if (!url) continue;
        const unreadCount = Math.max(0, Number(raw.unread_count) || 0);
        const normalized = {
          url,
          unread: Boolean(raw.unread) || unreadCount > 0,
          unread_count: unreadCount,
          last_activity_at: Number(raw.last_activity_at) || null,
        };
        const existing = apiCaptured.conversations.get(url);
        if (!existing) {
          apiCaptured.conversations.set(url, normalized);
        } else {
          // Later API snapshots are authoritative for read state.
          existing.unread = normalized.unread;
          existing.unread_count = normalized.unread_count;
          existing.last_activity_at =
            Math.max(existing.last_activity_at || 0, normalized.last_activity_at || 0) || null;
        }
      }
    }
    if (state.meta && typeof state.meta === 'object') {
      const incoming = state.meta;
      apiCaptured.meta = {
        seenRequests: Math.max(
          apiCaptured.meta.seenRequests || 0,
          Number(incoming.seenRequests) || 0
        ),
        responses: Math.max(apiCaptured.meta.responses || 0, Number(incoming.responses) || 0),
        ok: Boolean(apiCaptured.meta.ok || incoming.ok),
        error: incoming.error
          ? String(incoming.error).slice(0, 160)
          : incoming.ok
            ? null
            : apiCaptured.meta.error,
        updatedAt: incoming.updatedAt || apiCaptured.meta.updatedAt,
      };
    }
    return apiCaptured.conversations.size;
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    const data = event.data;
    if (!data || data.source !== API_MESSAGE_SOURCE_NETWORK) return;
    if (data.type !== 'CAPTURED_CONVERSATIONS') return;
    mergeApiCapturedState(data.state);
  });

  function requestCapturedConversations(timeoutMs = 350) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        window.removeEventListener('message', handler);
        clearTimeout(timer);
        resolve(apiCaptured.conversations.size);
      };
      const handler = (event) => {
        if (event.source !== window) return;
        const data = event.data;
        if (!data || data.source !== API_MESSAGE_SOURCE_NETWORK) return;
        if (data.type !== 'CAPTURED_CONVERSATIONS') return;
        mergeApiCapturedState(data.state);
        finish();
      };
      const timer = setTimeout(finish, timeoutMs);
      window.addEventListener('message', handler);
      try {
        window.postMessage(
          { source: API_MESSAGE_SOURCE_CONTENT, type: 'GET_CAPTURED_CONVERSATIONS' },
          window.location.origin
        );
      } catch {
        finish();
      }
    });
  }

  function runMessengerDiagnostic(timeoutMs = 25000) {
    return new Promise((resolve) => {
      const requestId = `diag-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
      let settled = false;
      const finish = (result) => {
        if (settled) return;
        settled = true;
        window.removeEventListener('message', handler);
        clearTimeout(timer);
        resolve(result);
      };
      const handler = (event) => {
        if (event.source !== window) return;
        const data = event.data;
        if (!data || data.source !== API_MESSAGE_SOURCE_NETWORK) return;
        if (data.type !== 'MESSENGER_DIAGNOSTIC_RESULT') return;
        if (String(data.requestId || '') !== requestId) return;
        finish(data.result || null);
      };
      const timer = setTimeout(
        () =>
          finish({
            ok: false,
            status: 0,
            count: 0,
            unreadCount: 0,
            nextCursor: null,
            threadIds: [],
            conversations: [],
            error: 'Tempo esgotado no diagnóstico messengerConversations.',
          }),
        timeoutMs
      );
      window.addEventListener('message', handler);
      try {
        window.postMessage(
          {
            source: API_MESSAGE_SOURCE_CONTENT,
            type: 'RUN_MESSENGER_DIAGNOSTIC',
            requestId,
          },
          window.location.origin
        );
      } catch {
        finish({
          ok: false,
          status: 0,
          count: 0,
          unreadCount: 0,
          nextCursor: null,
          threadIds: [],
          conversations: [],
          error: 'Não foi possível iniciar o diagnóstico messengerConversations.',
        });
      }
    });
  }

  function summarizeMessengerDiagnostic(result) {
    if (!result) return null;
    return {
      ok: Boolean(result.ok),
      status: Number(result.status) || 0,
      count: Number(result.count) || 0,
      unreadCount: Number(result.unreadCount) || 0,
      nextCursor:
        typeof result.nextCursor === 'string' ? result.nextCursor.slice(0, 120) : null,
      threadIds: Array.isArray(result.threadIds)
        ? result.threadIds.slice(0, 25).map((id) => String(id).slice(0, 200))
        : [],
      error: result.error ? String(result.error).slice(0, 160) : null,
    };
  }

  function findLoadMoreConversationsButton() {
    const candidates = Array.from(document.querySelectorAll('button, [role="button"], a'));
    for (const element of candidates) {
      if (!isVisible(element)) continue;
      const text = textOf(element);
      if (!text || text.length > 80) continue;
      if (LOAD_MORE_CONVERSATIONS_PATTERNS.some((pattern) => pattern.test(text))) {
        return element;
      }
    }
    return null;
  }

  async function scanConversationList(
    maxItems = CONVERSATION_SCAN_MAX_ITEMS,
    options = {}
  ) {
    const startedAt = Date.now();
    const limit = Math.max(1, Math.min(Number(maxItems) || CONVERSATION_SCAN_MAX_ITEMS, 1000));
    const diagnosticEnabled = Boolean(options.diagnostic);
    const unreadFilterActive = /(?:^|[?&])filter=unread(?:&|$)/i.test(window.location.search);
    const all = new Map();
    const mergeApi = () => {
      for (const [url, entry] of apiCaptured.conversations.entries()) {
        // API responses carry authoritative read/unread state; only DOM rows in the
        // unread filter need to be forced unread because the DOM lacks that metadata.
        const normalized = {
          ...entry,
          url,
          unread: Boolean(entry.unread),
          unread_count: Math.max(0, Number(entry.unread_count) || 0),
        };
        const existing = all.get(url);
        if (!existing) {
          all.set(url, normalized);
        } else {
          // API snapshot replaces any stale DOM-derived unread state for this URL.
          existing.unread = normalized.unread;
          existing.unread_count = normalized.unread_count;
          existing.last_activity_at =
            Math.max(existing.last_activity_at || 0, normalized.last_activity_at || 0) || null;
        }
      }
      return all.size;
    };
    const mergeDom = () => {
      for (const [url, entry] of extractConversationEntriesFromDom().entries()) {
        // Never let DOM heuristic override authoritative API read state.
        if (apiCaptured.conversations.has(url)) continue;
        const normalized = unreadFilterActive ? { ...entry, unread: true } : entry;
        const existing = all.get(url);
        if (!existing) {
          all.set(url, normalized);
        } else {
          existing.unread = existing.unread || normalized.unread;
          existing.unread_count = Math.max(
            existing.unread_count || 0,
            normalized.unread_count || 0
          );
        }
      }
      return all.size;
    };

    await requestCapturedConversations();
    mergeApi();
    let diagnosticSummary = null;
    if (diagnosticEnabled) {
      // Diagnostic is read-only: log status/counts/cursor/IDs only, never discovery.
      const diagnostic = await runMessengerDiagnostic();
      diagnosticSummary = summarizeMessengerDiagnostic(diagnostic);
    }
    let apiWaitRounds = 0;
    while (
      apiCaptured.conversations.size === 0 &&
      all.size === 0 &&
      Date.now() - startedAt < 12000
    ) {
      apiWaitRounds += 1;
      await sleep(450);
      await requestCapturedConversations();
    }
    mergeApi();

    let loadMoreClicks = 0;
    let pumpRounds = 0;
    let stagnantPumpRounds = 0;
    const pumpContainer = all.size ? findConversationListScrollContainer() : null;
    const originalPumpScrollTop = pumpContainer ? pumpContainer.scrollTop : null;
    while (
      apiCaptured.conversations.size > 0 &&
      all.size < limit &&
      pumpRounds < 8 &&
      Date.now() - startedAt < CONVERSATION_SCAN_TIMEOUT_MS
    ) {
      const button = findLoadMoreConversationsButton();
      const containerForPump = pumpContainer || findConversationListScrollContainer();
      if ((!button || loadMoreClicks >= 5) && !containerForPump) break;
      const beforeSize = all.size;
      const beforeResponses = apiCaptured.meta.responses || 0;
      const beforeSeen = apiCaptured.meta.seenRequests || 0;
      if (button && loadMoreClicks < 5) {
        button.click();
        loadMoreClicks += 1;
      } else if (containerForPump) {
        containerForPump.scrollTop = containerForPump.scrollHeight;
        containerForPump.dispatchEvent(new Event('scroll', { bubbles: true }));
      } else {
        break;
      }
      pumpRounds += 1;
      const outcome = await waitFor(() => {
        const size = mergeApi();
        if (size > beforeSize) return 'grew';
        if (
          (apiCaptured.meta.responses || 0) > beforeResponses ||
          (apiCaptured.meta.seenRequests || 0) > beforeSeen
        ) {
          return 'activity';
        }
        return null;
      }, 4000, 300);
      mergeApi();
      if (outcome === 'grew') {
        stagnantPumpRounds = 0;
        await sleep(400);
        continue;
      }
      stagnantPumpRounds += 1;
      if (outcome === 'activity') break;
      if (!containerForPump || stagnantPumpRounds >= 2) break;
      await sleep(400);
    }
    if (
      pumpContainer &&
      originalPumpScrollTop !== null &&
      originalPumpScrollTop !== pumpContainer.scrollTop
    ) {
      try {
        pumpContainer.scrollTop = originalPumpScrollTop;
        pumpContainer.dispatchEvent(new Event('scroll', { bubbles: true }));
      } catch {
        /* ignore */
      }
    }

    let container = null;
    let rounds = 0;
    if (!all.size) {
      await waitFor(() => {
        for (const anchor of document.querySelectorAll('a[href*="/messaging/thread/"]')) {
          if (threadUrlFromAnchor(anchor)) return true;
        }
        return false;
      }, 8000);
      mergeDom();
      const domContainer = findConversationListScrollContainer();
      container = domContainer;
      if (domContainer) {
        const originalScrollTop = domContainer.scrollTop;
        const setScrollTop = (value) => {
          domContainer.scrollTop = value;
          domContainer.dispatchEvent(new Event('scroll', { bubbles: true }));
        };
        if (domContainer.scrollTop > 0) {
          setScrollTop(0);
          await sleep(500);
          mergeDom();
        }
        let stagnantRounds = 0;
        while (
          rounds < CONVERSATION_SCAN_MAX_ROUNDS &&
          all.size < limit &&
          Date.now() - startedAt < CONVERSATION_SCAN_TIMEOUT_MS
        ) {
          const beforeSize = all.size;
          const beforeTop = domContainer.scrollTop;
          const beforeHeight = domContainer.scrollHeight;
          const step = Math.max(160, Math.floor(domContainer.clientHeight * 0.75));
          setScrollTop(Math.min(domContainer.scrollHeight, domContainer.scrollTop + step));
          let contentChanged = false;
          const waitStarted = Date.now();
          while (Date.now() - waitStarted < CONVERSATION_SCAN_WAIT_MS) {
            await sleep(220);
            const nowSize = mergeDom();
            if (nowSize > beforeSize || domContainer.scrollHeight > beforeHeight + 5) {
              contentChanged = true;
              break;
            }
          }
          const atBottom =
            domContainer.scrollTop + domContainer.clientHeight >= domContainer.scrollHeight - 2;
          const moved = domContainer.scrollTop > beforeTop + 2;
          rounds += 1;
          if (contentChanged) {
            stagnantRounds = 0;
          } else {
            stagnantRounds += 1;
          }
          if (atBottom && (!moved || stagnantRounds >= 2)) break;
          if (stagnantRounds >= 4) break;
        }
        if (originalScrollTop !== domContainer.scrollTop) {
          try {
            setScrollTop(originalScrollTop);
          } catch {
            /* ignore */
          }
        }
      }
      mergeDom();
    } else {
      mergeDom();
    }

    const conversations = Array.from(all.values()).slice(0, limit);
    const unreadCount = conversations.filter((item) => item.unread).length;
    const rawAnchors = Array.from(document.querySelectorAll('a[href*="/messaging/thread/"]'));
    const invalidUrls = [];
    for (const anchor of rawAnchors) {
      if (threadUrlFromAnchor(anchor)) continue;
      try {
        invalidUrls.push(new URL(anchor.href, window.location.origin).pathname);
      } catch {
        /* ignore malformed href */
      }
    }
    const apiCount = conversations.filter((item) =>
      apiCaptured.conversations.has(item.url)
    ).length;
    const domCount = Math.max(0, conversations.length - apiCount);
    const currentContainer = container || findConversationListScrollContainer();
    const apiMeta = apiCaptured.meta;
    return {
      conversations,
      debug: {
        url: window.location.href,
        path: window.location.pathname,
        filter: unreadFilterActive ? 'unread' : null,
        source: apiCount > 0 ? (domCount > 0 ? 'mixed' : 'api') : 'dom',
        apiConversations: apiCount,
        apiSeenRequests: apiMeta.seenRequests || 0,
        apiResponses: apiMeta.responses || 0,
        apiOk: Boolean(apiMeta.ok),
        apiError: apiMeta.error || null,
        apiDiagnostic: diagnosticSummary,
        apiWaitRounds,
        loadMoreClicks,
        rawAnchors: rawAnchors.length,
        validAnchors: rawAnchors.filter((anchor) => Boolean(threadUrlFromAnchor(anchor))).length,
        invalidUrls: Array.from(new Set(invalidUrls)).slice(0, 8),
        title: document.title,
        textSample: textOf(document.body).slice(0, 240),
        totalSeen: all.size,
        unread: unreadCount,
        rounds,
        hasScrollContainer: Boolean(currentContainer),
        containerClass: currentContainer?.className?.toString?.().slice(0, 160) || null,
        scrollTop: currentContainer?.scrollTop ?? null,
        clientHeight: currentContainer?.clientHeight ?? null,
        scrollHeight: currentContainer?.scrollHeight ?? null,
      },
    };
  }

  function canonicalCompanyUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value, window.location.origin);
      const parts = url.pathname.split('/').filter(Boolean);
      const index = parts.indexOf('company');
      if (index === -1 || !parts[index + 1]) return null;
      return `https://www.linkedin.com/company/${parts[index + 1]}`;
    } catch {
      return null;
    }
  }

  function cleanCompanyName(value) {
    return String(value || '')
      .replace(/\s+/g, ' ')
      .trim()
      .replace(/\s*\|\s*LinkedIn(?:\s*:.*)?$/i, '')
      .trim();
  }

  function findCompanyAboutRoot() {
    return (
      document.querySelector(
        '[data-test-id="about-us"], .core-section-container[data-test-id="about-us"], section[data-section="about"], #about'
      ) ||
      document.querySelector('main') ||
      document.body
    );
  }

  function extractCompanyDetail(root, key, labelPattern) {
    if (!root) return null;
    const direct =
      root.querySelector(`[data-test-id="about-us__${key}"] dd`) ||
      root.querySelector(`[data-test-id*="${key}"] dd`);
    if (direct) {
      const value = textOf(direct);
      if (value) return value;
    }
    for (const label of root.querySelectorAll('dt')) {
      if (!labelPattern.test(textOf(label))) continue;
      const next = label.nextElementSibling;
      if (next && /^DD$/i.test(next.tagName)) {
        const value = textOf(next);
        if (value) return value;
      }
      const dd = label.parentElement?.querySelector('dd');
      if (dd) {
        const value = textOf(dd);
        if (value) return value;
      }
    }
    for (const element of root.querySelectorAll('h3, h4, span, div')) {
      if (element.children.length > 0) continue;
      if (!labelPattern.test(textOf(element))) continue;
      const next = element.nextElementSibling;
      const nextValue = next ? textOf(next) : '';
      if (nextValue && nextValue.length <= 160 && !labelPattern.test(nextValue)) {
        return nextValue;
      }
      const parent = element.parentElement;
      if (parent) {
        const candidate = textOf(parent)
          .replace(textOf(element), '')
          .replace(/^[:：\s-]+/, '')
          .trim();
        if (candidate && candidate.length <= 160 && candidate !== textOf(element)) {
          return candidate;
        }
      }
    }
    return null;
  }

  function normalizeCompanyWebsite(rawValue) {
    const raw = String(rawValue || '').trim();
    if (!raw) return null;
    try {
      const url = new URL(raw, window.location.origin);
      const host = url.hostname.toLowerCase();
      if (host === 'linkedin.com' || host.endsWith('.linkedin.com')) {
        if (/\/redir\/redirect/i.test(url.pathname)) {
          const target = url.searchParams.get('url') || url.searchParams.get('q');
          if (target) return normalizeCompanyWebsite(target);
        }
        return null;
      }
      if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
      return url.toString().replace(/\/+$/, '');
    } catch {
      if (/^www\./i.test(raw) || /^[a-z0-9.-]+\.[a-z]{2,}(\/.*)?$/i.test(raw)) {
        return normalizeCompanyWebsite(`https://${raw}`);
      }
      return null;
    }
  }

  function extractCompanyWebsite(root) {
    if (!root) return null;
    const directAnchor = root.querySelector(
      '[data-test-id="about-us__website"] dd a[href], a[data-tracking-control-name="about_website"][href]'
    );
    if (directAnchor) {
      const value = normalizeCompanyWebsite(
        directAnchor.getAttribute('href') || directAnchor.href
      );
      if (value) return value;
    }
    for (const label of root.querySelectorAll('dt')) {
      if (!/^(website|site|página na web|pagina na web)$/i.test(textOf(label))) continue;
      const anchor = label.parentElement?.querySelector('dd a[href], a[href]');
      if (!anchor) continue;
      const value = normalizeCompanyWebsite(anchor.getAttribute('href') || anchor.href);
      if (value) return value;
    }
    return null;
  }

  function cityFromHeadquarters(value) {
    const raw = String(value || '')
      .replace(/\s+/g, ' ')
      .trim();
    if (!raw) return null;
    const first = raw.split(',')[0].trim();
    return (first || raw).slice(0, 120);
  }

  async function extractCompanySearchResults(max = 10) {
    await waitFor(() => {
      const cards = document.querySelectorAll(
        'li.reusable-search__result-container, li.search-result, .entity-result, li.artdeco-list__item'
      );
      for (const card of cards) {
        if (card.querySelector('a[href*="/company/"]')) return true;
      }
      return /nenhum resultado|no results found|não encontramos|no results/i.test(
        textOf(document.body)
      );
    }, 8000);
    const cards = Array.from(
      document.querySelectorAll(
        'li.reusable-search__result-container, li.search-result, .entity-result, li.artdeco-list__item'
      )
    );
    const seen = new Set();
    const companies = [];
    for (const card of cards) {
      let best = null;
      let name = '';
      for (const link of card.querySelectorAll('a[href*="/company/"]')) {
        const url = canonicalCompanyUrl(link.href);
        if (!url) continue;
        const candidate = cleanCompanyName(
          textOf(link.querySelector('span[aria-hidden="true"]') || link).split('\n')[0]
        );
        if (!name || (candidate && candidate.length > name.length && candidate.length <= 180)) {
          name = candidate;
          best = { url };
        }
      }
      if (!best || !name || seen.has(best.url)) continue;
      seen.add(best.url);
      companies.push({
        name: name.slice(0, 255),
        linkedin_url: best.url,
        subtitle: textOf(card.querySelector('.entity-result__primary-subtitle')) || null,
        location: textOf(card.querySelector('.entity-result__secondary-subtitle')) || null,
      });
      if (companies.length >= max) break;
    }
    return { companies, source_query: window.location.href };
  }

  async function captureCompanyInfo() {
    if (!window.location.pathname.startsWith('/company/')) {
      return {
        ok: false,
        status: 'failed',
        detail: 'Abra a página de uma empresa do LinkedIn (/company/...) antes de capturar.',
      };
    }
    const linkedinUrl = canonicalCompanyUrl(window.location.href);
    if (!linkedinUrl) {
      return { ok: false, status: 'failed', detail: 'URL da empresa no LinkedIn inválida.' };
    }
    const industryPattern = /^(indústria|industria|industry|setor|sector)$/i;
    const headquartersPattern = /^(sede|headquarters|localização|localizacao|location)$/i;
    await waitFor(() => {
      const root = findCompanyAboutRoot();
      if (!root) return false;
      return Boolean(
        extractCompanyDetail(root, 'industry', industryPattern) ||
          extractCompanyWebsite(root) ||
          /sobre|about/i.test(textOf(root).slice(0, 4000))
      );
    }, 6000);
    const root = findCompanyAboutRoot();
    const name =
      cleanCompanyName(
        textOf(document.querySelector('h1.top-card-layout__title, main h1, h1'))
      ) || null;
    const sectorRaw = extractCompanyDetail(root, 'industry', industryPattern);
    const headquartersRaw = extractCompanyDetail(root, 'headquarters', headquartersPattern);
    return {
      ok: true,
      status: 'done',
      name,
      profile_url: linkedinUrl,
      linkedin_url: linkedinUrl,
      sector: sectorRaw ? sectorRaw.slice(0, 120) : null,
      city: cityFromHeadquarters(headquartersRaw),
      site: extractCompanyWebsite(root),
      headquarters: headquartersRaw,
    };
  }

  function extractSearchResults(max = 50) {
    const cards = Array.from(
      document.querySelectorAll(
        'li.reusable-search__result-container, li.search-result, .entity-result'
      )
    );
    const seen = new Set();
    const profiles = [];
    for (const card of cards) {
      const link = card.querySelector('a[href*="/in/"]');
      if (!link) continue;
      const url = canonicalProfileUrl(link.href);
      if (!url || seen.has(url)) continue;
      seen.add(url);
      const name = cleanProfileName(
        textOf(
          card.querySelector(
            '.entity-result__title-text a span[aria-hidden="true"], .entity-result__title-text, a span[aria-hidden="true"]'
          ) || link
        ).split('\n')[0]
      );
      if (!name || /linkedin member|membro do linkedin/i.test(name)) continue;
      const headline = textOf(card.querySelector('.entity-result__primary-subtitle')) || null;
      const location = textOf(card.querySelector('.entity-result__secondary-subtitle')) || null;
      const degreeElement = card.querySelector(
        '.dist-value, .entity-result__simple-insight, [class*="dist-value"]'
      );
      let degree = normalizeDegree(textOf(degreeElement));
      if (!degree) degree = normalizeDegree((card.innerText || '').slice(0, 800));
      const mutualText = textOf(card.querySelector('.entity-result__simple-insight'));
      const mutual = /conex|connection|mútu/i.test(mutualText) ? mutualText : null;
      let company = null;
      if (headline) {
        const match = headline.match(/\b(?:na|no|at|em)\s+(.+)$/i);
        if (match && match[1].length <= 120) company = match[1].trim();
      }
      profiles.push({
        name,
        linkedin_url: url,
        headline,
        company,
        location,
        connection_degree: degree,
        mutual_connections: mutual,
        source_query: window.location.href,
      });
      if (profiles.length >= max) break;
    }
    return { profiles, source_query: window.location.href };
  }

  async function syncCurrentThread() {
    if (!window.location.pathname.startsWith('/messaging')) return;
    if (!getThreadId()) return;
    const payload = parseThread();
    if (!payload.messages.length && !payload.participant_name) return;
    chrome.runtime.sendMessage({ type: 'CONTENT_SYNC', payload }).catch(() => {});
  }

  function scheduleThreadSync() {
    if (parseScheduled || document.visibilityState !== 'visible') return;
    parseScheduled = true;
    setTimeout(() => {
      parseScheduled = false;
      syncCurrentThread();
    }, 2500);
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || !message.type) return;
    const respond = (value) => {
      try {
        sendResponse(value);
      } catch {
        /* the page may have navigated away */
      }
    };
    if (message.type === 'PING') {
      respond({ ok: true, page: window.location.pathname });
      return;
    }
    if (message.type === 'SYNC_CURRENT_THREAD') {
      parseThreadWithHistory()
        .then(respond)
        .catch((error) =>
          respond({ ok: false, status: 'failed', detail: String(error?.message || error) })
        );
      return true;
    }
    if (message.type === 'EXTRACT_THREAD_LINKS') {
      respond(extractThreadLinks(message.max || 25));
      return;
    }
    if (message.type === 'SCAN_CONVERSATION_LIST') {
      scanConversationList(message.maxItems || CONVERSATION_SCAN_MAX_ITEMS, {
        diagnostic: Boolean(message.diagnostic),
      })
        .then(respond)
        .catch((error) =>
          respond({ ok: false, status: 'failed', detail: String(error?.message || error) })
        );
      return true;
    }
    if (message.type === 'EXECUTE_ACTION') {
      executeAction(message.action)
        .then(respond)
        .catch((error) => respond({ ok: false, status: 'failed', detail: String(error?.message || error) }));
      return true;
    }
    if (message.type === 'EXTRACT_SEARCH_RESULTS') {
      respond(extractSearchResults(message.max || 50));
      return;
    }
    if (message.type === 'CAPTURE_CONTACT_INFO') {
      captureContactInfo()
        .then(respond)
        .catch((error) =>
          respond({ ok: false, status: 'failed', detail: String(error?.message || error) })
        );
      return true;
    }
    if (message.type === 'EXTRACT_COMPANY_SEARCH_RESULTS') {
      extractCompanySearchResults(message.max || 10)
        .then(respond)
        .catch((error) =>
          respond({ ok: false, status: 'failed', detail: String(error?.message || error) })
        );
      return true;
    }
    if (message.type === 'CAPTURE_COMPANY_INFO') {
      captureCompanyInfo()
        .then(respond)
        .catch((error) =>
          respond({ ok: false, status: 'failed', detail: String(error?.message || error) })
        );
      return true;
    }
  });

  window.addEventListener('load', () => {
    if (window.location.pathname.startsWith('/messaging')) scheduleThreadSync();
  });
  setInterval(() => {
    if (window.location.href !== lastHref) {
      lastHref = window.location.href;
      if (window.location.pathname.startsWith('/messaging')) scheduleThreadSync();
    }
  }, 3000);
  lastHref = window.location.href;
  if (window.location.pathname.startsWith('/messaging')) scheduleThreadSync();
})();
