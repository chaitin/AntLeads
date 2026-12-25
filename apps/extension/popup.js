const els = {
  baseUrl: document.getElementById('base-url'),
  token: document.getElementById('token'),
  enabled: document.getElementById('enabled'),
  autoSync: document.getElementById('auto-sync'),
  save: document.getElementById('save'),
  openAntleads: document.getElementById('open-antleads'),
  sync: document.getElementById('sync'),
  capture: document.getElementById('capture'),
  openSearch: document.getElementById('open-search'),
  captureContact: document.getElementById('capture-contact'),
  captureBatch: document.getElementById('capture-batch'),
  batchCard: document.getElementById('batch-card'),
  batchStatus: document.getElementById('batch-status'),
  batchDetail: document.getElementById('batch-detail'),
  batchError: document.getElementById('batch-error'),
  stopBatch: document.getElementById('stop-batch'),
  contactCard: document.getElementById('contact-card'),
  contactLead: document.getElementById('contact-lead'),
  contactPreview: document.getElementById('contact-preview'),
  applyContact: document.getElementById('apply-contact'),
  contactNote: document.getElementById('contact-note'),
  poll: document.getElementById('poll'),
  dot: document.getElementById('connection-dot'),
  logs: document.getElementById('logs'),
  remoteCard: document.getElementById('remote-card'),
  remoteStatus: document.getElementById('remote-status'),
  message: document.getElementById('message'),
  footerStatus: document.getElementById('footer-status'),
};

let currentBaseUrl = 'https://lead.uplay.com.br';
let contactPayload = null;

function sendMessage(message) {
  return chrome.runtime.sendMessage(message).then((response) => {
    if (!response) throw new Error('Sem resposta do service worker.');
    if (!response.ok) throw new Error(response.error || 'Falha na operação.');
    return response;
  });
}

function showMessage(text, kind = '') {
  els.message.textContent = text || '';
  els.message.className = `message ${kind}`.trim();
}

function formatTime(value) {
  if (!value) return 'nunca';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('pt-BR');
}

function renderLogs(logs) {
  els.logs.innerHTML = '';
  if (!logs || !logs.length) {
    const empty = document.createElement('div');
    empty.className = 'log-entry';
    empty.textContent = 'Nenhum evento ainda.';
    els.logs.appendChild(empty);
    return;
  }
  for (const entry of logs.slice(0, 40)) {
    const row = document.createElement('div');
    row.className = 'log-entry';
    const time = document.createElement('span');
    time.className = 'log-time';
    time.textContent = formatTime(entry.at);
    const text = document.createElement('span');
    text.textContent = entry.message;
    row.append(time, text);
    els.logs.appendChild(row);
  }
}

function applyState(state) {
  const config = state.config || {};
  currentBaseUrl = config.antleadsBaseUrl || currentBaseUrl;
  els.baseUrl.value = config.antleadsBaseUrl || '';
  els.token.value = '';
  els.token.placeholder = config.hasToken ? 'Token salvo (deixe em branco para manter)' : 'adk_...';
  els.enabled.checked = Boolean(config.enabled);
  els.autoSync.checked = Boolean(config.autoSync);
  els.footerStatus.textContent = `Último sync: ${formatTime(config.lastSyncAt)} · Último contato: ${formatTime(
    config.lastHeartbeatAt
  )} · v${config.version || ''}`;
  renderLogs(config.logs || []);
  const online =
    Boolean(config.hasToken) &&
    Boolean(config.enabled) &&
    config.lastHeartbeatAt &&
    Date.now() - new Date(config.lastHeartbeatAt).getTime() < 5 * 60 * 1000;
  els.dot.className = `dot ${online ? 'online' : 'offline'}`;
  els.dot.title = online ? 'Extensão conectada' : 'Extensão sem contato recente';
}

function renderRemoteStatus(status) {
  if (!status) {
    els.remoteCard.hidden = true;
    return;
  }
  els.remoteCard.hidden = false;
  els.remoteStatus.innerHTML = '';
  const actions = status.actions || {};
  const items = [
    ['Conexão', status.connected ? 'Online' : 'Offline'],
    ['Conversas', status.conversations ?? 0],
    ['Novos perfis', status.new_candidates ?? 0],
    ['Aguardando aprovação', actions.pending_approval ?? 0],
    ['Na fila', actions.queued ?? 0],
    ['Falhas/bloqueios', (actions.failed ?? 0) + (actions.blocked ?? 0)],
  ];
  for (const [label, value] of items) {
    const item = document.createElement('div');
    item.className = 'status-item';
    const strong = document.createElement('strong');
    strong.textContent = String(value);
    const caption = document.createElement('span');
    caption.textContent = label;
    item.append(strong, caption);
    els.remoteStatus.appendChild(item);
  }
}

async function refreshState() {
  try {
    const response = await sendMessage({ type: 'GET_STATE' });
    applyState(response);
  } catch (error) {
    showMessage(error.message, 'error');
  }
}

async function refreshRemoteStatus() {
  try {
    const response = await sendMessage({ type: 'GET_REMOTE_STATUS' });
    renderRemoteStatus(response.status);
    renderLogs(response.logs || []);
  } catch (error) {
    renderRemoteStatus(null);
    showMessage(error.message, 'error');
  }
}

async function ensureHostPermission(baseUrl) {
  let origin;
  try {
    origin = new URL(baseUrl).origin;
  } catch {
    throw new Error('URL do uPlay Leads inválida.');
  }
  const origins = [`${origin}/*`];
  const hasPermission = await chrome.permissions.contains({ origins });
  if (hasPermission) return;
  const granted = await chrome.permissions.request({ origins });
  if (!granted) throw new Error(`Permissão de acesso a ${origin} não concedida.`);
}

async function withButton(button, task) {
  const original = button.textContent;
  button.disabled = true;
  try {
    await task();
  } catch (error) {
    showMessage(error.message, 'error');
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

els.save.addEventListener('click', async () => {
  await withButton(els.save, async () => {
    const baseUrl = els.baseUrl.value.trim().replace(/\/+$/, '');
    if (!baseUrl) throw new Error('Informe a URL do uPlay Leads.');
    await ensureHostPermission(baseUrl);
    const payload = {
      type: 'SAVE_CONFIG',
      antleadsBaseUrl: baseUrl,
      enabled: els.enabled.checked,
      autoSync: els.autoSync.checked,
    };
    if (els.token.value.trim()) payload.antleadsToken = els.token.value.trim();
    await sendMessage(payload);
    showMessage('Configuração salva.', 'success');
    await refreshState();
    await refreshRemoteStatus();
  });
});

els.openAntleads.addEventListener('click', async () => {
  const baseUrl = els.baseUrl.value.trim().replace(/\/+$/, '') || currentBaseUrl;
  await chrome.tabs.create({ url: `${baseUrl}/linkedin` });
});

els.sync.addEventListener('click', async () => {
  await withButton(els.sync, async () => {
    showMessage('Sincronizando conversas no LinkedIn...');
    const response = await sendMessage({ type: 'SYNC_NOW', maxConversations: 25 });
    const result = response.result || {};
    if (result.no_unread) {
      showMessage('Nenhuma conversa não lida encontrada no filtro do LinkedIn.', 'success');
      await refreshState();
      await refreshRemoteStatus();
      return;
    }
    let message =
      `Sincronização concluída: ${result.conversations ?? 0} conversa(s), ` +
      `${result.messages ?? 0} mensagem(ns) nova(s).`;
    if ((result.unread_found ?? 0) > 0) {
      message += ` Não lidas: ${result.unread_synced ?? 0}/${result.unread_found} sincronizada(s).`;
      if ((result.remaining_unread ?? 0) > 0) {
        message += ` Restam ${result.remaining_unread} não lida(s) para o próximo clique.`;
      }
    } else if ((result.remaining_conversations ?? 0) > 0) {
      message += ` Restam ${result.remaining_conversations} conversa(s) na lista.`;
    }
    showMessage(message, 'success');
    await refreshState();
    await refreshRemoteStatus();
  });
});

els.openSearch.addEventListener('click', async () => {
  await chrome.tabs.create({
    url: 'https://www.linkedin.com/search/results/people/',
    active: true,
  });
});

els.capture.addEventListener('click', async () => {
  await withButton(els.capture, async () => {
    showMessage('Capturando perfis da busca ativa...');
    const response = await sendMessage({ type: 'CAPTURE_SEARCH' });
    const result = response.result || {};
    showMessage(
      `Busca capturada: ${result.created ?? 0} novo(s), ${result.updated ?? 0} atualizado(s), ${
        result.duplicates ?? 0
      } já existente(s).`,
      'success'
    );
    await refreshState();
    await refreshRemoteStatus();
  });
});

function renderContactPreview(response) {
  const result = response?.result || {};
  const payload = response?.payload || null;
  contactPayload = payload;
  els.contactCard.hidden = false;
  els.contactPreview.innerHTML = '';
  els.applyContact.hidden = true;
  els.applyContact.disabled = false;
  els.contactLead.textContent = result.matched
    ? `Lead: ${result.lead_name || result.lead_id || '—'} · ${result.profile_url || ''}`
    : `Nenhum lead encontrado para ${result.profile_url || 'este perfil'}.`;
  els.contactNote.textContent = result.detail || '';
  for (const field of result.fields || []) {
    const row = document.createElement('div');
    row.className = 'contact-field';
    const label = document.createElement('strong');
    label.textContent = field.label || field.field;
    const current = document.createElement('span');
    current.className = 'contact-current';
    current.textContent = `Atual: ${field.current || '—'}`;
    const captured = document.createElement('span');
    captured.className = 'contact-captured';
    captured.textContent = `Capturado: ${field.captured || '—'}`;
    row.append(label, current, captured);
    els.contactPreview.appendChild(row);
  }
  const hasChanges = (result.fields || []).some((field) => field.changed);
  if (result.matched && hasChanges) {
    els.applyContact.hidden = false;
    els.contactNote.textContent =
      result.detail || 'Revise os dados acima e clique em “Aplicar ao lead” para confirmar.';
  } else if (result.matched) {
    els.contactNote.textContent =
      result.detail || 'Os dados capturados já estão iguais aos do lead.';
  }
}

els.captureContact.addEventListener('click', async () => {
  await withButton(els.captureContact, async () => {
    showMessage('Lendo dados de contato do perfil...');
    const response = await sendMessage({ type: 'CAPTURE_PROFILE_CONTACT' });
    renderContactPreview(response);
    showMessage('Dados de contato capturados. Revise antes de aplicar.', 'success');
    await refreshState();
  });
});

els.applyContact.addEventListener('click', async () => {
  if (!contactPayload) return;
  await withButton(els.applyContact, async () => {
    showMessage('Aplicando dados ao lead...');
    const response = await sendMessage({
      type: 'APPLY_PROFILE_CONTACT',
      payload: contactPayload,
    });
    const result = response.result || {};
    els.applyContact.hidden = true;
    els.contactNote.textContent = `Dados aplicados: ${
      (result.updated_fields || []).join(', ') || 'nenhuma alteração'
    }.`;
    showMessage('Dados de contato aplicados ao lead.', 'success');
    contactPayload = null;
    await refreshRemoteStatus();
  });
});

function renderBatchState(state) {
  if (!state) {
    els.batchCard.hidden = true;
    els.captureBatch.disabled = false;
    return;
  }
  els.batchCard.hidden = false;
  const progress = state.total ? `${state.processed}/${state.total}` : 'consultando...';
  const counts = `E-mail/telefone preenchidos: ${state.filled ?? 0} · Sem dados: ${
    state.noData ?? 0
  } · Fora da rede (2º/3º): ${state.skipped ?? 0} · Falhas: ${state.failed ?? 0}`;
  if (state.running) {
    els.batchStatus.textContent = `Capturando ${progress}${
      state.current ? ` · Perfil atual: ${state.current}` : ''
    }`;
    els.batchDetail.textContent = counts;
    els.batchError.textContent = state.lastDetail || '';
    els.stopBatch.hidden = false;
    els.captureBatch.disabled = true;
  } else {
    els.batchStatus.textContent = `${
      state.canceled ? 'Captura interrompida' : 'Captura concluída'
    } (${progress})`;
    els.batchDetail.textContent = counts;
    els.batchError.textContent = state.lastDetail || '';
    els.stopBatch.hidden = true;
    els.captureBatch.disabled = false;
  }
}

async function refreshBatchState() {
  try {
    const response = await sendMessage({ type: 'GET_CONTACT_BATCH_STATE' });
    renderBatchState(response.state || null);
  } catch {
    /* ignore background temporarily unavailable */
  }
}

els.captureBatch.addEventListener('click', async () => {
  await withButton(els.captureBatch, async () => {
    showMessage('Iniciando captura em lote dos leads sem e-mail/telefone...');
    const response = await sendMessage({ type: 'START_CONTACT_BATCH', limit: 25 });
    renderBatchState(response.state || null);
    showMessage(
      'Captura em lote iniciada. Você pode fechar o popup; o progresso continua em segundo plano.',
      'success'
    );
  });
  await refreshBatchState();
});

els.stopBatch.addEventListener('click', async () => {
  try {
    await sendMessage({ type: 'STOP_CONTACT_BATCH' });
    showMessage('Parada solicitada: a captura para após o perfil atual.', 'success');
    await refreshBatchState();
  } catch (error) {
    showMessage(error.message, 'error');
  }
});

els.poll.addEventListener('click', async () => {
  await withButton(els.poll, async () => {
    showMessage('Processando fila...');
    const response = await sendMessage({ type: 'POLL_NOW' });
    showMessage(
      response.result?.processed
        ? 'Ação executada.'
        : 'Nenhuma ação disponível para execução agora.',
      'success'
    );
    await refreshState();
    await refreshRemoteStatus();
  });
});

refreshState().then(() => refreshRemoteStatus());
refreshBatchState();
setInterval(() => {
  refreshState();
  refreshBatchState();
}, 3000);
