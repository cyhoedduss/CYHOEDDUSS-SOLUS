const GEAR_SVG = '<svg class="tool-gear" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>';

let currentSessionId = null;
let currentTab = 'sessions';
let activeAbort = null;
let modelLoaded = false;
let pendingAttachments = [];

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

function formatBytes(n) {
  const num = Number(n || 0);
  if (!num) return '';
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(2)} MB`;
}

function isImageOutput(name) {
  return /\.(svg|png|jpe?g|webp)$/i.test(String(name || ''));
}

function buildFileCardEl(metaOrName) {
  const isObj = metaOrName && typeof metaOrName === 'object';
  const name = isObj ? String(metaOrName.saved_name || metaOrName.name || '') : String(metaOrName || '').trim();
  const safeName = esc(name);
  const url = (isObj && metaOrName.url) ? metaOrName.url : `/api/outputs/${encodeURIComponent(name)}`;
  const previewUrl = (isObj && metaOrName.preview_url) ? metaOrName.preview_url : `${url}?inline=1`;
  const sizeLabel = isObj ? formatBytes(metaOrName.size_bytes) : '';
  const isImg = (isObj && metaOrName.kind === 'image') || isImageOutput(name);

  const card = document.createElement('div');
  card.className = 'file-card';
  card.dataset.file = name;
  card.innerHTML = `
    ${isImg ? `<img class="file-card-preview" src="${esc(previewUrl)}" alt="${safeName}" loading="lazy" />` : ''}
    <div class="file-card-row">
      <div class="file-card-meta">
        <span class="file-card-name">${safeName}</span>
        ${sizeLabel ? `<span class="file-card-size">${esc(sizeLabel)}</span>` : ''}
      </div>
      <a class="file-card-btn" href="${esc(url)}" download="${safeName}">Unduh</a>
    </div>
  `;
  return card;
}

function cleanUserHistory(raw) {
  let text = String(raw || '');
  const wrapperRe = /Berikut isi lengkap file "([^"]+)" yang sudah dibaca sistem:\s*\n---\n[\s\S]*?\n---\nGunakan teks di atas untuk menjawab; jangan katakan tidak bisa mengakses file lokal\.\s*/g;
  const names = [];
  text = text.replace(wrapperRe, (_, name) => {
    names.push(name);
    return '';
  }).trim();
  if (names.length) {
    const prefix = names.map(n => `[Lampiran: ${n}]`).join(' ');
    return text ? `${prefix}\n${text}` : prefix;
  }
  return text;
}

function formatInlineMd(s) {
  const inlineCodes = [];
  let out = s.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = inlineCodes.length;
    inlineCodes.push(`<code>${code}</code>`);
    return `\u0000IC${idx}\u0000`;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/(^|[^*\w])\*([^\n*]+)\*(?!\*)/g, '$1<em>$2</em>');
  out = out.replace(/\[Lampiran:\s*([^\]]+)\]/g, '<span class="attach-ref">$1</span>');
  out = out.replace(/\[File:\s*([^\]]+)\]/g, (_, rawName) => {
    const clean = String(rawName || '').trim();
    const dl = `/api/outputs/${encodeURIComponent(clean)}`;
    const prev = `${dl}?inline=1`;
    const imgHtml = isImageOutput(clean) ? `<img class="file-card-preview" src="${prev}" alt="${clean}" loading="lazy" />` : '';
    return `<div class="file-card">${imgHtml}<div class="file-card-row"><div class="file-card-meta"><span class="file-card-name">${clean}</span></div><a class="file-card-btn" href="${dl}" download="${clean}">Unduh</a></div></div>`;
  });
  out = out.replace(/\u0000IC(\d+)\u0000/g, (_, i) => inlineCodes[Number(i)] || '');
  return out;
}

function renderMd(raw) {
  const codeBlocks = [];
  let src = String(raw || '').replace(/\r\n/g, '\n')
    .replace(/\$\\rightarrow\$/g, '→')
    .replace(/\$\\leftarrow\$/g, '←')
    .replace(/\$\\leftrightarrow\$/g, '↔')
    .replace(/\$\\Rightarrow\$/g, '⇒')
    .replace(/\$\\times\$/g, '×')
    .replace(/\$\\approx\$/g, '≈');
  src = src.replace(/```([\s\S]*?)```/g, (_, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${esc(code.trim())}</code></pre>`);
    return `\n\u0000CB${idx}\u0000\n`;
  });

  const lines = esc(src).split('\n');
  const html = [];
  let listType = null;
  let quoteLines = [];

  const closeList = () => {
    if (listType) {
      html.push(`</${listType}>`);
      listType = null;
    }
  };
  const closeQuote = () => {
    if (quoteLines.length) {
      html.push(`<blockquote class="md-quote">${quoteLines.join('<br>')}</blockquote>`);
      quoteLines = [];
    }
  };

  for (const line of lines) {
    const cbMatch = line.trim().match(/^\u0000CB(\d+)\u0000$/);
    if (cbMatch) {
      closeList();
      closeQuote();
      html.push(codeBlocks[Number(cbMatch[1])] || '');
      continue;
    }
    const qMatch = line.match(/^\s*&gt;\s?(.*)$/);
    if (qMatch) {
      closeList();
      quoteLines.push(formatInlineMd(qMatch[1]));
      continue;
    }
    closeQuote();

    const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
    if (hMatch) {
      closeList();
      const lvl = hMatch[1].length;
      const tag = lvl === 1 ? 'h3' : lvl === 2 ? 'h4' : 'h5';
      html.push(`<${tag} class="md-h md-h${lvl}">${formatInlineMd(hMatch[2])}</${tag}>`);
      continue;
    }

    const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
    if (ulMatch) {
      if (listType !== 'ul') {
        closeList();
        listType = 'ul';
        html.push('<ul class="md-list">');
      }
      html.push(`<li>${formatInlineMd(ulMatch[1])}</li>`);
      continue;
    }

    const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
    if (olMatch) {
      if (listType !== 'ol') {
        closeList();
        listType = 'ol';
        html.push('<ol class="md-list">');
      }
      html.push(`<li>${formatInlineMd(olMatch[1])}</li>`);
      continue;
    }

    closeList();
    if (!line.trim()) {
      if (html.length && !html[html.length - 1].endsWith('<br>')) {
        html.push('<br>');
      }
    } else {
      html.push(formatInlineMd(line) + '<br>');
    }
  }
  closeList();
  closeQuote();
  return html.join('').replace(/(<br>)+$/g, '');
}

function toggleSidebar(force) {
  const aside = document.getElementById('sidebar');
  const bd = document.getElementById('backdrop');
  const open = typeof force === 'boolean' ? force : !aside.classList.contains('open');
  aside.classList.toggle('open', open);
  bd.classList.toggle('show', open);
}

function syncFullscreenClass() {
  document.body.classList.toggle('zen-fs', !!document.fullscreenElement);
}

document.addEventListener('fullscreenchange', syncFullscreenClass);

function toggleFullscreen() {
  if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
    document.documentElement.requestFullscreen().then(syncFullscreenClass).catch(() => {
      document.body.classList.toggle('zen-fs');
    });
  } else if (document.fullscreenElement && document.exitFullscreen) {
    document.exitFullscreen().then(syncFullscreenClass).catch(() => {
      document.body.classList.remove('zen-fs');
    });
  } else {
    document.body.classList.toggle('zen-fs');
  }
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      detail = err.error || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

let _loadPollTimer = null;
async function refreshStatus() {
  try {
    const st = await api('/api/status');
    const dot = document.getElementById('srvDot');
    const txt = document.getElementById('srvText');
    const eng = document.getElementById('enginePill');
    const mod = document.getElementById('modelPill');
    modelLoaded = !!st.loaded;
    const isLoading = !!st.loading;
    dot.classList.toggle('on', !!st.online && !isLoading);
    txt.textContent = !st.online
      ? 'OFFLINE'
      : (isLoading ? 'MEMUAT MODEL...' : (st.loaded ? 'READY' : (st.idle_unloaded ? 'MODEL TIDUR' : 'STANDBY')));
    eng.textContent = `${st.engine || 'litert'}${st.backend ? ' · ' + st.backend : ''}`;
    mod.textContent = `model: ${st.model || '-'}${isLoading ? ' (loading...)' : (st.idle_unloaded ? ' (dilepas, menganggur)' : '')}`;
    if (isLoading && !_loadPollTimer) {
      _loadPollTimer = setTimeout(() => { _loadPollTimer = null; refreshStatus(); }, 1000);
    } else if (!isLoading && _loadPollTimer) {
      clearTimeout(_loadPollTimer);
      _loadPollTimer = null;
    }
  } catch (_) {
    document.getElementById('srvDot').classList.remove('on');
    document.getElementById('srvText').textContent = 'OFFLINE';
  }
}

let lastUserEl = null;
const turnSpacer = document.createElement('div');
turnSpacer.id = 'turn-spacer';
turnSpacer.setAttribute('aria-hidden', 'true');
turnSpacer.style.cssText = 'flex:0 0 auto;width:100%;height:0px;pointer-events:none;';

function ensureTurnSpacerAtEnd() {
  const box = document.getElementById('messages');
  if (!box) return;
  if (box.lastElementChild !== turnSpacer) box.appendChild(turnSpacer);
}

let lastSpacerH = 0;
function updateTurnBottomSpace(force = false) {
  const box = document.getElementById('messages');
  if (!box || !lastUserEl || !box.contains(lastUserEl)) {
    if (lastSpacerH !== 0) {
      lastSpacerH = 0;
      turnSpacer.style.height = '0px';
    }
    return 0;
  }
  ensureTurnSpacerAtEnd();
  const viewH = box.clientHeight;
  const userTop = lastUserEl.offsetTop;
  const spacerTop = turnSpacer.offsetTop;
  const usedH = Math.max(lastUserEl.offsetHeight, spacerTop - userTop) + 24;
  const needed = Math.max(0, Math.floor(viewH - usedH));
  // Jangan pangkas turnSpacer saat keyboard sedang terbuka (input fokus),
  // agar scrollHeight tidak menyusut & browser tidak menjepit scrollTop ke bawah.
  const kbOpen = document.activeElement && document.activeElement.id === 'input';
  if (!force && kbOpen && needed < lastSpacerH) {
    return userTop;
  }
  if (force || needed > lastSpacerH || lastSpacerH - needed >= 32 || (needed === 0 && lastSpacerH !== 0)) {
    if (needed !== lastSpacerH) {
      lastSpacerH = needed;
      turnSpacer.style.height = `${needed}px`;
    }
  }
  return userTop;
}

let pinScrollRaf = null;
function stopPinScrollAnim() {
  if (pinScrollRaf !== null) {
    window.cancelAnimationFrame(pinScrollRaf);
    pinScrollRaf = null;
  }
}

function animatePinUserBubbleToTop(el, duration = 320, onDone = null) {
  const box = document.getElementById('messages');
  if (!box || !el || !box.contains(el)) {
    if (typeof onDone === 'function') onDone();
    return;
  }
  stopPinScrollAnim();
  userInterruptedPin = false;
  lastUserEl = el;
  const fromTop = box.scrollTop;
  const cachedTargetTop = Math.max(0, updateTurnBottomSpace(true) - 12);
  const start = performance.now();
  const step = (now) => {
    pinScrollRaf = null;
    if (!lastUserEl || !box.contains(lastUserEl)) {
      if (typeof onDone === 'function') onDone();
      return;
    }
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    if (t < 1) {
      box.scrollTop = fromTop + (cachedTargetTop - fromTop) * eased;
      pinScrollRaf = window.requestAnimationFrame(step);
    } else {
      box.scrollTop = Math.max(0, lastUserEl.offsetTop - 12);
      if (typeof onDone === 'function') onDone();
    }
  };
  pinScrollRaf = window.requestAnimationFrame(step);
}

function pinUserBubbleToTop(el, forceSpacer = false) {
  const box = document.getElementById('messages');
  if (!box || !el || !box.contains(el)) return;
  lastUserEl = el;
  const userTop = updateTurnBottomSpace(forceSpacer);
  if (pinScrollRaf !== null) return;
  const topTarget = Math.max(0, userTop - 12);
  if (Math.abs(box.scrollTop - topTarget) > 1) {
    box.scrollTop = topTarget;
  }
}

// Jaga posisi percakapan saat ukuran area chat berubah (keyboard buka/tutup):
// - Saat pinUntil aktif (habis Kirim): tumbuhin spacer monotonik & kunci bubble user di atas.
// - Saat keyboard buka biasa: ikutkan scroll hanya jika ujung jawaban panjang tertutup keyboard.
// - Saat keyboard tutup biasa: biarkan posisi tetap (tidak menarik jawaban pendek ke bawah).
let pinUntil = 0;
let pinRafId = null;
let lastMsgViewH = 0;
let userInterruptedPin = false;
const msgBoxEl = document.getElementById('messages');

function cancelActivePin() {
  userInterruptedPin = true;
  pinUntil = 0;
  stopPinScrollAnim();
}

if (msgBoxEl) {
  lastMsgViewH = msgBoxEl.clientHeight;
  msgBoxEl.addEventListener('touchstart', cancelActivePin, { passive: true });
  msgBoxEl.addEventListener('wheel', cancelActivePin, { passive: true });
}

if (window.ResizeObserver && msgBoxEl) {
  new ResizeObserver(() => {
    if (pinRafId !== null) return;
    pinRafId = window.requestAnimationFrame(() => {
      pinRafId = null;
      const box = msgBoxEl;
      const viewH = box.clientHeight;
      if (performance.now() < pinUntil && lastUserEl && !userInterruptedPin) {
        if (!box.contains(lastUserEl)) {
          lastMsgViewH = viewH;
          return;
        }
        ensureTurnSpacerAtEnd();
        const userTop = lastUserEl.offsetTop;
        const spacerTop = turnSpacer.offsetTop;
        const usedH = Math.max(lastUserEl.offsetHeight, spacerTop - userTop) + 24;
        const needed = Math.max(0, Math.floor(viewH - usedH));
        if (needed > lastSpacerH) {
          lastSpacerH = needed;
          turnSpacer.style.height = `${needed}px`;
        }
        if (pinScrollRaf === null) {
          const topTarget = Math.max(0, userTop - 12);
          if (Math.abs(box.scrollTop - topTarget) > 1) {
            box.scrollTop = topTarget;
          }
        }
        lastMsgViewH = viewH;
        return;
      }
      if (lastMsgViewH > 0 && viewH !== lastMsgViewH) {
        const delta = lastMsgViewH - viewH;
        const inputFocused = document.activeElement && document.activeElement.id === 'input';
        if (delta > 0 && inputFocused) {
          const realBottom = Math.max(0, box.scrollHeight - lastSpacerH);
          const target = Math.max(0, realBottom - viewH);
          if (target > box.scrollTop + 1) {
            box.scrollTop = target;
          }
        }
      }
      lastMsgViewH = viewH;
    });
  }).observe(msgBoxEl);
}

function appendMessage(role, content, extraBadge = '', opts = {}) {
  const box = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = `msg ${role}`;
  const body = document.createElement('div');
  body.className = 'msg-body';
  body.innerHTML = renderMd(role === 'user' ? cleanUserHistory(content) : content);
  div.appendChild(body);

  if (extraBadge) {
    const note = document.createElement('div');
    note.className = 'tool-note';
    note.innerHTML = `<span class="mem-badge">${esc(extraBadge)}</span>`;
    div.appendChild(note);
  }

  if (role === 'assistant') {
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const btn = document.createElement('button');
    btn.className = 'copy-btn';
    btn.textContent = 'Salin';
    btn.onclick = () => {
      navigator.clipboard?.writeText(body.innerText || content || '').catch(() => {});
      btn.textContent = 'Tersalin';
      setTimeout(() => { btn.textContent = 'Salin'; }, 1200);
    };
    const ttsBtn = createTtsBtn(() => outTextOrBody(body, content));
    if (ttsBtn) actions.appendChild(ttsBtn);
    actions.appendChild(btn);
    div.appendChild(actions);
  }

  ensureTurnSpacerAtEnd();
  box.insertBefore(div, turnSpacer);
  if (opts.scroll !== false) box.scrollTop = box.scrollHeight;
  return body;
}

async function loadSessions(selectFirst = false) {
  const data = await api('/api/sessions');
  const sessions = data.sessions || [];
  if (selectFirst && !currentSessionId && sessions.length) {
    currentSessionId = sessions[0].id;
  }
  return sessions;
}

const PAGE_MSG_LIMIT = 35;

function createMsgEl(role, content, extraBadge = '') {
  const div = document.createElement('div');
  div.className = `msg ${role}`;
  const body = document.createElement('div');
  body.className = 'msg-body';
  body.innerHTML = renderMd(role === 'user' ? cleanUserHistory(content) : content);
  div.appendChild(body);
  if (extraBadge) {
    const note = document.createElement('div');
    note.className = 'tool-note';
    note.innerHTML = `<span class="mem-badge">${esc(extraBadge)}</span>`;
    div.appendChild(note);
  }
  if (role === 'assistant') {
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const btn = document.createElement('button');
    btn.className = 'copy-btn';
    btn.textContent = 'Salin';
    btn.onclick = () => {
      navigator.clipboard?.writeText(body.innerText || content || '').catch(() => {});
      btn.textContent = 'Tersalin';
      setTimeout(() => { btn.textContent = 'Salin'; }, 1200);
    };
    const ttsBtn = createTtsBtn(() => outTextOrBody(body, content));
    if (ttsBtn) actions.appendChild(ttsBtn);
    actions.appendChild(btn);
    div.appendChild(actions);
  }
  return div;
}

function attachLoadMoreBtn(box, sessionId, oldestId) {
  const oldBtn = document.getElementById('loadMoreBtn');
  if (oldBtn) oldBtn.remove();
  if (!oldestId) return;
  const wrap = document.createElement('div');
  wrap.id = 'loadMoreBtn';
  wrap.style.cssText = 'text-align:center;margin:2px 0 6px;';
  const btn = document.createElement('button');
  btn.className = 'sm';
  btn.textContent = 'Muat pesan lebih lama';
  btn.onclick = async () => {
    btn.disabled = true;
    btn.textContent = 'Memuat...';
    try {
      const prevH = box.scrollHeight;
      const prevTop = box.scrollTop;
      const more = await api(`/api/messages?session_id=${encodeURIComponent(sessionId)}&limit=${PAGE_MSG_LIMIT}&before_id=${encodeURIComponent(oldestId)}`);
      const older = more.messages || [];
      const frag = document.createDocumentFragment();
      for (const m of older) frag.appendChild(createMsgEl(m.role, m.content));
      wrap.after(frag);
      box.scrollTop = prevTop + (box.scrollHeight - prevH);
      if (more.has_more && older.length) {
        attachLoadMoreBtn(box, sessionId, older[0].id);
      } else {
        wrap.remove();
      }
    } catch (_) {
      btn.disabled = false;
      btn.textContent = 'Coba lagi';
    }
  };
  wrap.appendChild(btn);
  box.insertBefore(wrap, box.firstChild);
}

async function loadMessages(sessionId) {
  const box = document.getElementById('messages');
  box.innerHTML = '';
  lastUserEl = null;
  lastSpacerH = 0;
  turnSpacer.style.height = '0px';
  if (!sessionId) {
    document.getElementById('compassBar').textContent = 'Topik: sesi baru';
    return;
  }
  const data = await api(`/api/messages?session_id=${encodeURIComponent(sessionId)}&limit=${PAGE_MSG_LIMIT}`);
  document.getElementById('compassBar').textContent = `Topik: ${data.title || 'siap mengobrol'}`;
  const msgs = data.messages || [];
  for (const m of msgs) {
    appendMessage(m.role, m.content);
  }
  if (data.has_more && msgs.length) {
    attachLoadMoreBtn(box, sessionId, msgs[0].id);
  }
  if (!msgs.length) {
    appendMessage('assistant', 'Halo Partner! SOLUS v2 siap menggunakan model `.litertlm`. Tulis pesan di bawah untuk mulai.');
  }
}

async function switchTab(tab, btn) {
  currentTab = tab;
  document.querySelectorAll('.side-tabs button').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  else {
    const match = document.querySelector(`.side-tabs button[data-tab="${tab}"]`);
    if (match) match.classList.add('active');
  }
  const body = document.getElementById('sideBody');
  body.innerHTML = '<div class="empty">Memuat...</div>';
  try {
    if (tab === 'sessions') await renderSessionsTab(body);
    else if (tab === 'memories') await renderMemoriesTab(body);
    else if (tab === 'persona') await renderPersonaTab(body);
    else if (tab === 'models') await renderModelsTab(body);
    else if (tab === 'network') await renderNetworkTab(body);
  } catch (err) {
    body.innerHTML = `<div class="err-msg">Gagal memuat: ${esc(err.message)}</div>`;
  }
}

async function renderSessionsTab(body) {
  const sessions = await loadSessions();
  body.innerHTML = `<button class="primary" onclick="newSession()">+ Sesi Baru</button>`;
  if (!sessions.length) {
    body.innerHTML += '<div class="empty">Belum ada sesi.</div>';
  } else {
    for (const s of sessions) {
      const card = document.createElement('div');
      card.className = `item-card ${s.id === currentSessionId ? 'active' : ''}`;
      card.innerHTML = `
        <span class="item-title" onclick="openSession('${esc(s.id)}')">${esc(s.title)}</span>
        <button class="sm danger" onclick="removeSession('${esc(s.id)}')">Hapus</button>
      `;
      body.appendChild(card);
    }
  }
  let noteCount = 0;
  let notePreview = '';
  try {
    const nData = await api('/api/notes');
    const items = Array.isArray(nData.items) ? nData.items : [];
    noteCount = items.length;
    if (noteCount > 0) {
      notePreview = items[0].text.slice(0, 32) + (items[0].text.length > 32 ? '...' : '');
    }
  } catch (_) {}
  const lbl = document.createElement('div');
  lbl.className = 'section-label';
  lbl.style.marginTop = '14px';
  lbl.textContent = `Catatan (${noteCount})`;
  body.appendChild(lbl);
  const noteCard = document.createElement('div');
  noteCard.className = 'item-card';
  noteCard.style.cursor = 'pointer';
  noteCard.onclick = () => openNotesView();
  noteCard.innerHTML = `
    <span class="item-title">📝 ${noteCount ? esc(notePreview) : 'Buka catatan.md'}</span>
    <span class="mem-badge">${noteCount}</span>
  `;
  body.appendChild(noteCard);
}

async function openNotesView() {
  const body = document.getElementById('sideBody');
  if (!body) return;
  let items = [];
  try {
    const data = await api('/api/notes');
    items = Array.isArray(data.items) ? data.items : [];
  } catch (err) {
    body.innerHTML = `<div class="err-msg">Gagal memuat catatan: ${esc(err.message)}</div>`;
    return;
  }
  body.innerHTML = `
    <button class="sm" onclick="renderSessionsTab(document.getElementById('sideBody'))">← Kembali ke Sesi</button>
    <div class="section-label" style="margin-top:10px;">Catatan Aktif (${items.length})</div>
    <div class="row-inline" style="margin-bottom:8px;">
      <input id="noteQuickInput" type="text" placeholder="Tambah catatan (mis. 3 hari lagi meeting)" onkeydown="if(event.key==='Enter'){event.preventDefault();addNoteFromSidebar();}" />
      <button class="primary sm" onclick="addNoteFromSidebar()">Simpan</button>
    </div>
    <div id="sideNotesList"></div>
  `;
  const list = document.getElementById('sideNotesList');
  if (!items.length) {
    list.innerHTML = '<div class="empty">Tidak ada catatan aktif.</div>';
    return;
  }
  for (const it of items) {
    const card = document.createElement('div');
    card.className = 'item-card';
    const badge = it.countdown ? `${it.countdown}` : `${it.date_label}`;
    card.innerHTML = `
      <span class="item-title"><span class="mem-badge">${esc(badge)}</span>${esc(it.num + '. ' + it.text)}</span>
      <button class="sm danger" onclick="completeNoteFromSidebar('${esc(String(it.num))}')">×</button>
    `;
    list.appendChild(card);
  }
}

async function addNoteFromSidebar() {
  const input = document.getElementById('noteQuickInput');
  const text = (input?.value || '').trim();
  if (!text) return;
  await api('/api/notes', { method: 'POST', body: JSON.stringify({ action: 'add', text }) });
  await openNotesView();
}

async function completeNoteFromSidebar(num) {
  await api('/api/notes', { method: 'POST', body: JSON.stringify({ action: 'complete', target: String(num) }) });
  await openNotesView();
}

async function newSession() {
  const res = await api('/api/sessions', { method: 'POST', body: JSON.stringify({ title: 'Sesi Baru' }) });
  currentSessionId = res.session.id;
  await loadMessages(currentSessionId);
  await renderSessionsTab(document.getElementById('sideBody'));
  toggleSidebar(false);
}

async function openSession(id) {
  currentSessionId = id;
  await loadMessages(id);
  await renderSessionsTab(document.getElementById('sideBody'));
  toggleSidebar(false);
}

async function removeSession(id) {
  await api(`/api/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
  if (currentSessionId === id) {
    currentSessionId = null;
    await loadSessions(true);
    await loadMessages(currentSessionId);
  }
  await renderSessionsTab(document.getElementById('sideBody'));
}

async function renderMemoriesTab(body) {
  const data = await api('/api/memories');
  const memories = data.memories || [];
  body.innerHTML = `
    <div class="section-label">Tambah Memori</div>
    <input id="memInput" type="text" placeholder="Fakta penting untuk diingat..." />
    <div class="row-inline">
      <input id="memTag" type="text" placeholder="Tag (mis. preferensi)" value="umum" />
      <button class="primary" onclick="addMemory()">Simpan</button>
    </div>
    <div class="hint">Tip cepat di chat: <code>/ingat ...</code></div>
    <div class="section-label">Tersimpan (${memories.length})</div>
    <div id="memList"></div>
  `;
  const list = document.getElementById('memList');
  if (!memories.length) list.innerHTML = '<div class="empty">Belum ada memori.</div>';
  window._memCache = memories;
  for (const m of memories) {
    const c = document.createElement('div');
    c.className = 'item-card';
    c.innerHTML = `
      <span class="item-title"><span class="mem-badge">${esc(m.tag)}</span>${esc(m.content)}</span>
      <button class="sm" onclick="startEditMemory('${esc(m.id)}')">Edit</button>
      <button class="sm danger" onclick="delMemory('${esc(m.id)}')">×</button>
    `;
    list.appendChild(c);
  }
}

function startEditMemory(id) {
  const mem = (window._memCache || []).find((x) => x.id === id);
  if (!mem) return;
  const list = document.getElementById('memList');
  if (!list) return;
  const existing = document.getElementById('memEditBox');
  if (existing) existing.remove();
  const box = document.createElement('div');
  box.id = 'memEditBox';
  box.className = 'item-card';
  box.style.flexDirection = 'column';
  box.style.alignItems = 'stretch';
  box.style.gap = '6px';
  box.innerHTML = `
    <div class="section-label">Edit Memori</div>
    <input id="memEditContent" type="text" value="${esc(mem.content)}" />
    <div class="row-inline">
      <input id="memEditTag" type="text" value="${esc(mem.tag || 'umum')}" placeholder="Tag" />
      <button class="primary sm" onclick="saveEditMemory('${esc(mem.id)}')">Simpan</button>
      <button class="sm" onclick="document.getElementById('memEditBox')?.remove()">Batal</button>
    </div>
  `;
  list.prepend(box);
  document.getElementById('memEditContent')?.focus();
}

async function saveEditMemory(id) {
  const content = (document.getElementById('memEditContent')?.value || '').trim();
  const tag = (document.getElementById('memEditTag')?.value || 'umum').trim();
  if (!content) return;
  await api('/api/memories/update', { method: 'POST', body: JSON.stringify({ id, content, tag }) });
  await renderMemoriesTab(document.getElementById('sideBody'));
}

async function addMemory() {
  const content = (document.getElementById('memInput').value || '').trim();
  const tag = (document.getElementById('memTag').value || 'umum').trim();
  if (!content) return;
  await api('/api/memories', { method: 'POST', body: JSON.stringify({ content, tag }) });
  await renderMemoriesTab(document.getElementById('sideBody'));
}

async function delMemory(id) {
  await api(`/api/memories/${encodeURIComponent(id)}`, { method: 'DELETE' });
  await renderMemoriesTab(document.getElementById('sideBody'));
}

async function renderPersonaTab(body) {
  const data = await api('/api/persona');
  body.innerHTML = `
    <div class="section-label">Persona Standar SOLUS</div>
    <div class="hint">Instruksi ini dikirim sebagai system prompt di setiap obrolan.</div>
    <textarea id="personaInput" class="side-textarea">${esc(data.persona || '')}</textarea>
    <div class="row-inline">
      <button class="primary" onclick="savePersona()">Simpan Persona</button>
      <button onclick="resetPersona()">Reset Default</button>
    </div>
    <div id="personaMsg" class="status-msg"></div>
  `;
}

async function savePersona() {
  const text = document.getElementById('personaInput').value;
  await api('/api/persona', { method: 'POST', body: JSON.stringify({ persona: text }) });
  document.getElementById('personaMsg').textContent = 'Persona tersimpan.';
}

async function resetPersona() {
  const res = await api('/api/persona', { method: 'POST', body: JSON.stringify({ reset: true }) });
  document.getElementById('personaInput').value = res.persona || '';
  document.getElementById('personaMsg').textContent = 'Persona dikembalikan ke default.';
}

async function renderModelsTab(body) {
  const [mData, sData] = await Promise.all([api('/api/models'), api('/api/settings')]);
  const models = mData.models || [];
  const st = sData.settings || {};

  let opts = `<option value="">(otomatis pilih model pertama)</option>`;
  for (const m of models) {
    const sel = st.model_path === m.path ? 'selected' : '';
    const sizeLabel = m.size_gb ? ` (${m.size_gb} GB)` : '';
    opts += `<option value="${esc(m.path)}" ${sel}>${esc(m.name)}${sizeLabel}</option>`;
  }

  body.innerHTML = `
    <div class="section-label">Engine &amp; Backend</div>
    <div>
      <label class="field-label">Engine Aktif</label>
      <select id="setEngine">
        <option value="litert" ${st.engine === 'litert' ? 'selected' : ''}>LiteRT-LM (.litertlm lokal)</option>
        <option value="openai" ${st.engine === 'openai' ? 'selected' : ''}>OpenAI-compatible (HTTP/LAN)</option>
      </select>
    </div>
    <div>
      <label class="field-label">Model .litertlm (${models.length} ditemukan)</label>
      <select id="setModelPath">${opts}</select>
    </div>
    <div class="row-inline">
      <div>
        <label class="field-label">Backend</label>
        <select id="setBackend">
          <option value="gpu" ${st.backend === 'gpu' ? 'selected' : ''}>GPU (disarankan)</option>
          <option value="cpu" ${st.backend === 'cpu' ? 'selected' : ''}>CPU</option>
          <option value="npu" ${st.backend === 'npu' ? 'selected' : ''}>NPU</option>
        </select>
      </div>
      <div>
        <label class="field-label">Cache Shader</label>
        <select id="setCache">
          <option value="disk" ${st.cache === 'disk' ? 'selected' : ''}>Disk</option>
          <option value="no" ${st.cache === 'no' ? 'selected' : ''}>Tanpa Cache</option>
        </select>
      </div>
    </div>
    <div class="row-inline">
      <div>
        <label class="field-label">Max KV Tokens</label>
        <input id="setMaxCtx" type="number" min="512" max="131072" step="512" value="${esc(st.max_num_tokens || 4096)}" />
      </div>
      <div>
        <label class="field-label">CPU Threads</label>
        <input id="setThreads" type="number" min="1" max="16" value="${esc(st.cpu_threads || 2)}" />
      </div>
    </div>
    <div class="row-inline">
      <div>
        <label class="field-label">Max Output</label>
        <input id="setMaxOut" type="number" min="64" max="8192" step="64" value="${esc(st.max_tokens || 512)}" />
      </div>
      <div>
        <label class="field-label">Temperature</label>
        <input id="setTemp" type="number" min="0" max="2" step="0.05" value="${esc(st.temperature ?? 0.7)}" />
      </div>
    </div>
    <div class="row-inline">
      <div>
        <label class="field-label">Mode Vision</label>
        <select id="setVision">
          <option value="1" ${st.vision_enabled === true ? 'selected' : ''}>Aktif</option>
          <option value="0" ${st.vision_enabled !== true ? 'selected' : ''}>Nonaktif (hemat RAM)</option>
        </select>
      </div>
      <div>
        <label class="field-label">Tool Calling</label>
        <select id="setTools">
          <option value="1" ${st.tools_enabled === true ? 'selected' : ''}>Aktif</option>
          <option value="0" ${st.tools_enabled !== true ? 'selected' : ''}>Nonaktif (prefill cepat)</option>
        </select>
      </div>
    </div>
    <div class="field">
      <label>Mode Thinking (penalaran internal model)</label>
      <select id="setThinking">
        <option value="0" ${st.thinking_enabled !== true ? 'selected' : ''}>OFF (cepat, disarankan)</option>
        <option value="1" ${st.thinking_enabled === true ? 'selected' : ''}>ON (lebih lambat)</option>
      </select>
    </div>
    <div class="row-inline">
      <button class="primary" onclick="saveSettings()">Simpan &amp; Terapkan</button>
      <button onclick="preloadModel()">Muat Model</button>
    </div>
    <div id="modelMsg" class="status-msg"></div>
    <div class="hint">Direktori pindai: <code>/sdcard/Download/cyhoedduss-solus</code></div>
    ${renderVoiceSettingsHtml()}
  `;
  populateVoiceOptions();
}

async function saveSettings() {
  const payload = {
    engine: document.getElementById('setEngine').value,
    model_path: document.getElementById('setModelPath').value,
    backend: document.getElementById('setBackend').value,
    cache: document.getElementById('setCache').value,
    max_num_tokens: Number(document.getElementById('setMaxCtx').value || 4096),
    cpu_threads: Number(document.getElementById('setThreads').value || 2),
    max_tokens: Number(document.getElementById('setMaxOut').value || 512),
    temperature: Number(document.getElementById('setTemp').value || 0.7),
    vision_enabled: document.getElementById('setVision').value === '1',
    tools_enabled: document.getElementById('setTools').value === '1',
    thinking_enabled: document.getElementById('setThinking').value === '1',
  };
  await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
  document.getElementById('modelMsg').textContent = 'Pengaturan diterapkan.';
  await refreshStatus();
}

async function preloadModel() {
  const msg = document.getElementById('modelMsg');
  msg.textContent = 'Memuat model (pertama kali di GPU bisa ~60 detik)...';
  try {
    const res = await api('/api/models/load', { method: 'POST' });
    msg.textContent = `Model siap: ${res.status.model || '-'} (${res.status.backend || '-'})`;
    await refreshStatus();
  } catch (err) {
    msg.className = 'err-msg';
    msg.textContent = `Gagal memuat: ${err.message}`;
  }
}

async function renderNetworkTab(body) {
  const data = await api('/api/settings');
  const st = data.settings || {};
  body.innerHTML = `
    <div class="section-label">Adapter OpenAI-Compatible</div>
    <div class="hint">Fleksibel untuk menghubungkan SOLUS ke <code>litert-lm serve</code> (port 9379), server SOLUS lain, atau backend OpenAI-compatible di LAN.</div>
    <div>
      <label class="field-label">Base URL</label>
      <input id="netBaseUrl" type="text" placeholder="http://127.0.0.1:9379" value="${esc(st.openai_base_url || '')}" />
    </div>
    <div>
      <label class="field-label">Nama Model (opsional)</label>
      <input id="netModel" type="text" placeholder="gemma-4-E2B-it" value="${esc(st.openai_model || '')}" />
    </div>
    <div>
      <label class="field-label">API Key (opsional)</label>
      <input id="netApiKey" type="password" placeholder="${st.openai_api_key_set ? '(sudah tersimpan)' : 'kosongkan jika lokal'}" />
    </div>
    <div class="row-inline">
      <button class="primary" onclick="saveNetwork(true)">Pakai Remote</button>
      <button onclick="saveNetwork(false)">Kembali ke Lokal</button>
    </div>
    <div id="netMsg" class="status-msg"></div>
  `;
}

async function saveNetwork(useOpenAI) {
  const payload = {
    engine: useOpenAI ? 'openai' : 'litert',
    openai_base_url: document.getElementById('netBaseUrl').value.trim(),
    openai_model: document.getElementById('netModel').value.trim(),
  };
  const key = document.getElementById('netApiKey').value.trim();
  if (key) payload.openai_api_key = key;
  await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
  document.getElementById('netMsg').textContent = useOpenAI ? 'Mode OpenAI-compatible aktif.' : 'Kembali ke engine LiteRT-LM lokal.';
  await refreshStatus();
}


let slashCommandsCache = null;
let slashActiveIndex = 0;
const FALLBACK_SLASH_COMMANDS = [
  { cmd: '/catat', usage: '/catat <teks>', desc: 'Tambah catatan baru ke catatan.md', insert: '/catat ' },
  { cmd: '/catatan', usage: '/catatan [filter]', desc: 'Lihat catatan (kosong, hari ini, kemarin, besok, kata kunci)', insert: '/catatan ' },
  { cmd: '/selesai', usage: '/selesai <target>', desc: 'Tandai selesai & hapus catatan (nomor, kata kunci, tanggal)', insert: '/selesai ' },
  { cmd: '/ingat', usage: '/ingat <fakta>', desc: 'Simpan fakta ke memori jangka panjang', insert: '/ingat ' },
];

async function ensureSlashCommands() {
  if (slashCommandsCache && slashCommandsCache.length) return slashCommandsCache;
  try {
    const res = await fetch('/api/commands');
    if (!res.ok) return FALLBACK_SLASH_COMMANDS;
    const data = await res.json();
    const list = Array.isArray(data.commands) ? data.commands : [];
    if (list.length) {
      slashCommandsCache = list;
      return list;
    }
  } catch (_) {}
  return FALLBACK_SLASH_COMMANDS;
}


function renderSlashMatches(matches) {
  const menu = document.getElementById('slashMenu');
  if (!menu || !matches.length) {
    hideSlashMenu();
    return;
  }
  slashActiveIndex = Math.min(slashActiveIndex, matches.length - 1);
  const esc = (s) => String(s).replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  menu.innerHTML = matches.map((c, idx) =>
    `<button type="button" class="slash-item${idx === slashActiveIndex ? ' active' : ''}" onclick="applySlashCommand('${c.insert}')">` +
    `<span class="slash-cmd">${esc(c.usage)}</span>` +
    `<span class="slash-desc">${esc(c.desc)}</span>` +
    `</button>`
  ).join('');
  menu.style.display = 'block';
}

function hideSlashMenu() {
  const menu = document.getElementById('slashMenu');
  if (menu) {
    menu.style.display = 'none';
    menu.innerHTML = '';
  }
  slashActiveIndex = 0;
}

function applySlashCommand(insertText) {
  const input = document.getElementById('input');
  if (!input) return;
  input.value = insertText;
  hideSlashMenu();
  input.focus();
}

async function onComposerInput() {
  const input = document.getElementById('input');
  const menu = document.getElementById('slashMenu');
  if (!input || !menu) return;
  const val = input.value || '';
  if (!val.startsWith('/') || val.includes(' ') || val.includes('\n')) {
    hideSlashMenu();
    return;
  }
  const cmds = await ensureSlashCommands();
  const q = val.toLowerCase();
  const matches = cmds.filter((c) => c.cmd.toLowerCase().startsWith(q));
  if (!matches.length) {
    hideSlashMenu();
    return;
  }
  renderSlashMatches(matches);
}

function onKey(e) {
  const menu = document.getElementById('slashMenu');
  const menuOpen = menu && menu.style.display !== 'none';
  if (e.key === 'Escape' && menuOpen) {
    e.preventDefault();
    hideSlashMenu();
    return;
  }
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    hideSlashMenu();
    sendOrStop();
  }
}

async function sendOrStop() {
  if (activeAbort) {
    fetch('/api/stop', { method: 'POST' }).catch(() => {});
    activeAbort.abort();
    return;
  }
  const input = document.getElementById('input');
  const text = (input.value || '').trim();
  const atts = pendingAttachments.slice();
  if (!text && !atts.length) return;
  input.value = '';
  pendingAttachments = [];
  renderAttachStrip();

  resetTtsStream();
  const btn = document.getElementById('sendBtn');
  btn.textContent = 'Stop';
  activeAbort = new AbortController();

  const userBody = appendMessage('user', text || '', '', { scroll: false });
  if (atts.length) {
    const mediaBox = document.createElement('div');
    mediaBox.className = 'msg-attach';
    atts.forEach(a => {
      if (a.kind === 'image') {
        mediaBox.innerHTML += `<img src="${esc(a.preview_url)}" alt="${esc(a.name)}" />`;
      } else {
        mediaBox.innerHTML += `<span class="mem-badge">📄 ${esc(a.name)}</span>`;
      }
    });
    userBody.parentElement.insertBefore(mediaBox, userBody);
  }
  const assistantBody = appendMessage('assistant', '', '', { scroll: false });
  const userDiv = userBody.parentElement;
  const __solusPinUser = userDiv;
  const tpsPill = document.getElementById('tpsPill');
  const started = performance.now();
  let outText = '';
  let shownLen = 0;
  let rafId = null;
  let streamDone = false;
  let committedLen = 0;
  let committedEl = null;
  let tailEl = null;
  const splitIncrementalMd = (src) => {
    const fences = (src.match(/```/g) || []).length;
    if (fences % 2 === 1) return { committed: '', tail: src };
    const cut = src.lastIndexOf('\n\n');
    if (cut < 0) return { committed: '', tail: src };
    return { committed: src.slice(0, cut + 2), tail: src.slice(cut + 2) };
  };
  const renderIncremental = (src, withCursor) => {
    const { committed, tail } = splitIncrementalMd(src);
    if (!committedEl || !tailEl || !assistantBody.contains(committedEl) || !assistantBody.contains(tailEl)) {
      assistantBody.innerHTML = '';
      committedEl = document.createElement('div');
      committedEl.className = 'md-committed';
      tailEl = document.createElement('div');
      tailEl.className = 'md-tail';
      assistantBody.appendChild(committedEl);
      assistantBody.appendChild(tailEl);
      committedLen = 0;
    }
    if (committed.length > committedLen) {
      committedEl.insertAdjacentHTML('beforeend', renderMd(committed.slice(committedLen)) + '<br>');
      committedLen = committed.length;
    }
    tailEl.innerHTML = (tail ? renderMd(tail) : '') + (withCursor ? '<span class="stream-cursor"></span>' : '');
  };
  let tokenCount = 0;
  let lastTpsAt = 0;
  let firstDeltaAt = 0;
  let statusTimer = null;
  const msgBox = document.getElementById('messages');

  const stopSmooth = () => {
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
  };
  // Efek mengetik 60 FPS tersinkronisasi vsync (requestAnimationFrame).
  const renderSmoothFrame = () => {
    rafId = null;
    if (streamDone || outText.length <= shownLen) return;
    shownLen += Math.max(1, Math.ceil((outText.length - shownLen) / 6));
    renderIncremental(outText.slice(0, shownLen), true);
    if (shownLen < outText.length) scheduleSmooth();
  };
  const scheduleSmooth = () => {
    if (rafId === null) rafId = window.requestAnimationFrame(renderSmoothFrame);
  };
  let toolStrip = null;
  const usedTools = new Set();
  const labelBase = modelLoaded ? 'Berpikir...' : 'Memuat model...';

  const renderThinking = () => {
    const secs = Math.floor((performance.now() - started) / 1000);
    assistantBody.innerHTML = `<span class="thinking-status"><span class="thinking-diamond">${'◇◈◆◈'[secs % 4]}</span>${esc(labelBase.replace(/\.+$/, ''))}${'.'.repeat(secs % 3 + 1)} (${secs}s)</span>`;
  };
  const stopThinking = () => {
    if (statusTimer) {
      clearInterval(statusTimer);
      statusTimer = null;
    }
  };
  let pinAnimDone = false;
  let pendingDoneEv = null;
  const flushBufferedStream = () => {
    if (pendingDoneEv) {
      const ev = pendingDoneEv;
      pendingDoneEv = null;
      stopThinking();
      streamDone = true;
      stopSmooth();
      if (outText) {
        shownLen = outText.length;
        assistantBody.innerHTML = renderMd(outText);
        updateTurnBottomSpace();
      }
      if (ev.tok_per_s) tpsPill.textContent = `${Number(ev.tok_per_s).toFixed(1)} tok/s`;
      if (ev.badge) {
        const note = document.createElement('div');
        note.className = 'tool-note';
        note.innerHTML = `<span class="mem-badge">${esc(ev.badge)}</span>`;
        assistantBody.parentElement.appendChild(note);
      }
    } else if (outText && !streamDone) {
      stopThinking();
      scheduleSmooth();
    }
  };
  renderThinking();
  statusTimer = setInterval(renderThinking, 1000);
  pinUntil = performance.now() + 900;
  const pinFinished = new Promise((resolve) => {
    animatePinUserBubbleToTop(__solusPinUser, 320, () => {
      pinAnimDone = true;
      window.setTimeout(resolve, 60);
    });
  });

  try {
    // Tunggu animasi keyboard turun + bubble naik selesai agar GPU Mali-G57 tidak rebutan dengan prefill LiteRT-LM.
    await pinFinished;
    if (activeAbort && activeAbort.signal.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: currentSessionId, message: text, attachments: atts }),
      signal: activeAbort.signal
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.startsWith('data:')) continue;
        const raw = line.slice(5).trim();
        if (!raw) continue;
        let ev;
        try { ev = JSON.parse(raw); } catch (_) { continue; }
        if (ev.type === 'session') {
          currentSessionId = ev.session_id;
          if (ev.title) document.getElementById('compassBar').textContent = `Topik: ${ev.title}`;
        } else if (ev.type === 'tool') {
          if (!toolStrip) {
            toolStrip = document.createElement('div');
            toolStrip.className = 'tool-strip';
            assistantBody.parentElement.insertBefore(toolStrip, assistantBody);
          }
          const tName = ev.name || 'tool';
          const isDone = ev.state === 'done';
          const safeToolSel = (typeof CSS !== 'undefined' && typeof CSS.escape === 'function')
            ? CSS.escape(tName)
            : String(tName).replace(/["\\]/g, '\\$&');
          let chip = toolStrip.querySelector(`.tool-live-chip[data-tool="${safeToolSel}"]`);
          if (!chip) {
            usedTools.add(tName);
            chip = document.createElement('span');
            chip.className = 'tool-live-chip';
            chip.dataset.tool = tName;
            toolStrip.appendChild(chip);
          }
          chip.classList.toggle('done', isDone);
          chip.innerHTML = `${GEAR_SVG}<span>${esc(tName)}</span>`;

        } else if (ev.type === 'delta') {
          outText += ev.text || '';
          if (getVoicePrefs().voiceMode && ev.text) feedTtsStream(ev.text);
          tokenCount += Math.max(1, (ev.text || '').split(/\s+/).filter(Boolean).length);
          if (pinAnimDone) {
            stopThinking();
            if (toolStrip) {
              toolStrip.querySelectorAll('.tool-live-chip:not(.done)').forEach(c => {
                c.classList.add('done');
                const tName = c.dataset.tool || '';
                c.innerHTML = `${GEAR_SVG}<span>${esc(tName)}</span>`;
              });
            }
            scheduleSmooth();
          }
          const now = performance.now();
          if (!firstDeltaAt && ev.text) firstDeltaAt = now;
          if (firstDeltaAt && now - lastTpsAt >= 250) {
            lastTpsAt = now;
            const secs = Math.max(0.05, (now - firstDeltaAt) / 1000);
            tpsPill.textContent = `${(tokenCount / secs).toFixed(1)} tok/s`;
          }
        } else if (ev.type === 'done') {
          if (!pinAnimDone) {
            pendingDoneEv = ev;
            continue;
          }
          stopThinking();
          streamDone = true;
          stopSmooth();
          if (outText) {
            shownLen = outText.length;
            assistantBody.innerHTML = renderMd(outText);
            updateTurnBottomSpace();
          }
          if (ev.tok_per_s) tpsPill.textContent = `${Number(ev.tok_per_s).toFixed(1)} tok/s`;
          if (getVoicePrefs().voiceMode) flushTtsStream(outText);
          if (ev.badge) {
            const note = document.createElement('div');
            note.className = 'tool-note';
            note.innerHTML = `<span class="mem-badge">${esc(ev.badge)}</span>`;
            assistantBody.parentElement.appendChild(note);
          }
        } else if (ev.type === 'file' && ev.file) {
          const parent = assistantBody.parentElement;
          let fcWrap = parent.querySelector('.file-card-strip');
          if (!fcWrap) {
            fcWrap = document.createElement('div');
            fcWrap.className = 'file-card-strip';
            const actions = parent.querySelector('.msg-actions');
            if (actions) parent.insertBefore(fcWrap, actions);
            else parent.appendChild(fcWrap);
          }
          fcWrap.appendChild(buildFileCardEl(ev.file));

        } else if (ev.type === 'error') {
          stopThinking();
          assistantBody.innerHTML = `<span class="err-msg">Error: ${esc(ev.error)}</span>`;
        }
      }
    }
    if (!streamDone && outText && getVoicePrefs().voiceMode) {
      flushTtsStream(outText);
    }
    if (!outText && !assistantBody.querySelector('.err-msg')) {
      assistantBody.textContent = '(tidak ada respons)';
    }
  } catch (err) {
    streamDone = true;
    stopSmooth();
    if (err.name === 'AbortError') {
      assistantBody.innerHTML = renderMd(outText || '(dihentikan)');
    } else {
      assistantBody.innerHTML = `<span class="err-msg">Gagal: ${esc(err.message)}</span>`;
    }
  } finally {
    streamDone = true;
    stopSmooth();
    stopThinking();
    activeAbort = null;
    btn.textContent = 'Kirim';
    refreshStatus();
  }
}

async function shutdownServer() {
  if (!confirm('Kembali ke menu utama SOLUS?')) return;
  try { await api('/api/shutdown', { method: 'POST' }); } catch (_) {}
  document.body.innerHTML = '<div style="padding:28px;color:#fbbf24;text-align:center;">Kembali ke menu utama SOLUS di Termux. Kamu bisa menutup tab ini.</div>';
}

(async function init() {
  await refreshStatus();
  await loadSessions(true);
  await loadMessages(currentSessionId);
  await switchTab('sessions');
  setInterval(() => { if (!document.hidden) refreshStatus(); }, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStatus(); });
})();

(function bindVisualViewport() {
  const input = document.getElementById('input');
  const headerEl = document.querySelector('header');
  const mainEl = document.querySelector('.main');
  const chatWrapEl = document.querySelector('.chat-wrap');
  let viewportTimer = null;
  let vvRafId = null;
  let lastViewportKey = '';
  let spaceTimer = null;

  function lockOuterScroll() {
    if (mainEl && mainEl.scrollTop !== 0) mainEl.scrollTop = 0;
    if (chatWrapEl && chatWrapEl.scrollTop !== 0) chatWrapEl.scrollTop = 0;
    if (document.documentElement.scrollTop !== 0) document.documentElement.scrollTop = 0;
    if (document.body && document.body.scrollTop !== 0) document.body.scrollTop = 0;
    if (window.scrollY !== 0 || window.scrollX !== 0) window.scrollTo(0, 0);
  }

  // Android (Chrome/WebView) sudah mengubah tinggi layout sendiri lewat interactive-widget=resizes-content.
  const nativeResize = /Android/.test(navigator.userAgent) && /Chrome|Firefox/.test(navigator.userAgent);

  let lastOffsetTop = -1;
  function updateVisualViewport() {
    if (nativeResize) {
      const vv = window.visualViewport;
      const offsetTop = vv ? Math.max(0, Math.round(vv.offsetTop)) : 0;
      if (offsetTop !== lastOffsetTop) {
        lastOffsetTop = offsetTop;
        document.documentElement.style.setProperty('--app-top', `${offsetTop}px`);
        if (document.body) {
          const _app = document.getElementById('app'); if (_app) _app.style.top = `${offsetTop}px`;
        }
      }
      if (spaceTimer !== null) window.clearTimeout(spaceTimer);
      spaceTimer = window.setTimeout(() => {
        spaceTimer = null;
        if (typeof pinUntil !== 'undefined' && performance.now() < pinUntil && lastUserEl && !userInterruptedPin) {
          if (pinScrollRaf === null) pinUserBubbleToTop(lastUserEl, true);
        } else if (typeof updateTurnBottomSpace === 'function') {
          updateTurnBottomSpace();
        }
      }, 150);
      lockOuterScroll();
      return;
    }
    const vv = window.visualViewport;
    const height = Math.max(1, Math.round(vv ? vv.height : window.innerHeight));
    const offsetTop = vv ? Math.max(0, Math.round(vv.offsetTop)) : 0;
    const headerH = headerEl ? headerEl.getBoundingClientRect().height : 0;
    const key = `${height}|${offsetTop}|${headerH}`;
    if (key === lastViewportKey) {
      lockOuterScroll();
      return;
    }
    lastViewportKey = key;
    document.documentElement.style.setProperty('--app-height', `${height}px`);
    document.documentElement.style.setProperty('--app-top', `${offsetTop}px`);
    if (document.body) {
      const _app = document.getElementById('app'); if (_app) _app.style.top = `${offsetTop}px`;
      document.body.style.height = `${height}px`;
    }
    if (mainEl) {
      const panelH = Math.max(100, Math.floor(height - headerH));
      mainEl.style.height = `${panelH}px`;
      mainEl.style.maxHeight = `${panelH}px`;
      mainEl.style.flex = '0 0 auto';
      if (chatWrapEl) {
        chatWrapEl.style.height = `${panelH}px`;
        chatWrapEl.style.maxHeight = `${panelH}px`;
        chatWrapEl.style.flex = '1 1 auto';
      }
    }
    if (spaceTimer !== null) window.clearTimeout(spaceTimer);
    spaceTimer = window.setTimeout(() => {
      spaceTimer = null;
      if (typeof pinUntil !== 'undefined' && performance.now() < pinUntil && lastUserEl && !userInterruptedPin) {
        if (pinScrollRaf === null) pinUserBubbleToTop(lastUserEl, true);
      } else if (typeof updateTurnBottomSpace === 'function') {
        updateTurnBottomSpace();
      }
    }, 150);
    lockOuterScroll();
  }

  function requestViewportUpdate() {
    if (vvRafId !== null) return;
    vvRafId = window.requestAnimationFrame(() => {
      vvRafId = null;
      updateVisualViewport();
    });
  }

  function scheduleViewportSync() {
    updateVisualViewport();
    requestViewportUpdate();
    if (viewportTimer !== null) window.clearTimeout(viewportTimer);
    viewportTimer = window.setTimeout(() => {
      viewportTimer = null;
      updateVisualViewport();
    }, 280);
  }

  if (mainEl) mainEl.addEventListener('scroll', lockOuterScroll, { passive: true });
  if (chatWrapEl) chatWrapEl.addEventListener('scroll', lockOuterScroll, { passive: true });
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', updateVisualViewport);
    window.visualViewport.addEventListener('scroll', updateVisualViewport);
  }
  window.addEventListener('resize', requestViewportUpdate);
  window.addEventListener('scroll', lockOuterScroll, { passive: true });
  if (input) {
    input.addEventListener('focus', scheduleViewportSync);
    input.addEventListener('blur', scheduleViewportSync);
  }
  updateVisualViewport();
  window.__solusSyncViewport = updateVisualViewport;
})();

function renderAttachStrip() {
  const strip = document.getElementById('attachStrip');
  if (!strip) return;
  if (!pendingAttachments.length) {
    strip.style.display = 'none';
    strip.innerHTML = '';
    return;
  }
  strip.style.display = 'flex';
  strip.innerHTML = '';
  pendingAttachments.forEach((att, idx) => {
    const chip = document.createElement('div');
    chip.className = 'attach-chip';
    if (att.kind === 'image') {
      chip.innerHTML = `<img src="${esc(att.preview_url)}" alt="" /><span>${esc(att.name)}</span><button onclick="removeAttachment(${idx})">×</button>`;
    } else {
      chip.innerHTML = `<span>📄 ${esc(att.name)}</span><button onclick="removeAttachment(${idx})">×</button>`;
    }
    strip.appendChild(chip);
  });
}

function removeAttachment(idx) {
  pendingAttachments.splice(idx, 1);
  renderAttachStrip();
}

async function onFilePicked(e) {
  const file = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const res = await api('/api/upload', {
        method: 'POST',
        body: JSON.stringify({ name: file.name, data_b64: String(reader.result || '') })
      });
      if (res.attachment) {
        pendingAttachments.push(res.attachment);
        renderAttachStrip();
      }
    } catch (err) {
      alert('Gagal upload: ' + err.message);
    }
  };
  reader.readAsDataURL(file);
}



// === MnemosVoice (STT RecognizerIntent + Android TTS + Web Speech fallback) ===
const VOICE_PREFS_KEY = 'solus_voice_prefs';
let activeTtsBtn = null;
let webRecognition = null;

function hasNativeVoice() {
  return typeof window.MnemosVoice !== 'undefined'
    && window.MnemosVoice !== null
    && typeof window.MnemosVoice.listen === 'function';
}

function hasNativeTts() {
  return hasNativeVoice() && typeof window.MnemosVoice.speak === 'function';
}

function hasWebSpeech() {
  return 'SpeechRecognition' in window || 'webkitSpeechRecognition' in window;
}

function canTts() {
  return hasNativeTts() || ('speechSynthesis' in window);
}

function getVoicePrefs() {
  const def = { lang: 'id-ID', rate: 1.5, pitch: 1.0, voice: '', voiceMode: false };
  try {
    const raw = JSON.parse(localStorage.getItem(VOICE_PREFS_KEY) || '{}');
    return {
      lang: typeof raw.lang === 'string' && raw.lang.trim() ? raw.lang.trim() : def.lang,
      rate: 1.5,
      pitch: Number.isFinite(Number(raw.pitch)) ? Math.min(1.2, Math.max(0.8, Number(raw.pitch))) : def.pitch,
      voice: typeof raw.voice === 'string' ? raw.voice : def.voice,
      voiceMode: Boolean(raw.voiceMode !== undefined ? raw.voiceMode : raw.autoSpeak),
    };
  } catch {
    return def;
  }
}

let _voiceSaveTimer = null;
function saveVoicePrefs(patch, syncServer = true) {
  const next = { ...getVoicePrefs(), ...patch };
  try { localStorage.setItem(VOICE_PREFS_KEY, JSON.stringify(next)); } catch {}
  if (hasNativeTts() && typeof window.MnemosVoice.setVoice === 'function') {
    try { window.MnemosVoice.setVoice(next.voice || ''); } catch {}
  }
  syncVoiceModeUi(next.voiceMode);
  if (syncServer) {
    clearTimeout(_voiceSaveTimer);
    _voiceSaveTimer = setTimeout(() => {
      api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({
          voice_mode: Boolean(next.voiceMode),
          voice_lang: next.lang,
          voice_name: next.voice,
          voice_rate: next.rate,
          voice_pitch: next.pitch,
        }),
      }).catch(() => {});
    }, 220);
  }
  return next;
}

async function loadVoicePrefsFromServer() {
  try {
    const data = await api('/api/settings');
    const st = data && data.settings;
    if (!st) return;
    if (st.voice_mode !== undefined || st.voice_rate !== undefined || st.voice_name !== undefined) {
      saveVoicePrefs({
        voiceMode: Boolean(st.voice_mode),
        lang: st.voice_lang || 'id-ID',
        voice: st.voice_name || '',
        rate: 1.5,
        pitch: st.voice_pitch ?? 1.0,
      }, false);
      populateVoiceOptions();
    }
  } catch {}
}

let ttsStreamBuf = '';
let ttsStreamStarted = false;
let ttsStreamUsed = false;

function resetTtsStream() {
  ttsStreamBuf = '';
  ttsStreamStarted = false;
  ttsStreamUsed = false;
  stopSpeech();
}

function enqueueSentence(rawChunk) {
  const clean = stripForSpeech(rawChunk);
  if (!clean) return;
  const prefs = getVoicePrefs();
  if (hasNativeTts()) {
    try {
      if (!ttsStreamStarted || typeof window.MnemosVoice.enqueueSpeak !== 'function') {
        window.MnemosVoice.speak(clean, prefs.lang, prefs.rate, prefs.pitch);
        ttsStreamStarted = true;
      } else {
        window.MnemosVoice.enqueueSpeak(clean, prefs.lang, prefs.rate, prefs.pitch);
      }
      ttsStreamUsed = true;
    } catch {}
    return;
  }
  if ('speechSynthesis' in window) {
    const u = new SpeechSynthesisUtterance(clean);
    u.lang = prefs.lang;
    u.rate = prefs.rate;
    u.pitch = prefs.pitch;
    if (!ttsStreamStarted) {
      try { window.speechSynthesis.cancel(); } catch {}
      ttsStreamStarted = true;
    }
    window.speechSynthesis.speak(u);
    ttsStreamUsed = true;
  }
}

const _TTS_ABBREV_RE = /(?:\b(?:mis|dll|dst|dsb|dr|drs|ir|hj|prof|no|rp|hlm|tgl|s\.d)|\b\d{1,3})\.$/i;

function findSmoothCut(buf, minLen) {
  const re = /(\n{2,}|[.!?]+\s+)/g;
  let m;
  while ((m = re.exec(buf)) !== null) {
    const end = m.index + m[0].length;
    if (end < minLen) continue;
    const before = buf.slice(0, m.index + (m[0].trim() ? 1 : 0)).trim();
    if (_TTS_ABBREV_RE.test(before)) continue;
    return end;
  }
  return -1;
}

function feedTtsStream(delta) {
  ttsStreamBuf += delta;
  while (true) {
    const minLen = ttsStreamStarted ? 110 : 32;
    const cut = findSmoothCut(ttsStreamBuf, minLen);
    if (cut > 0) {
      const chunk = ttsStreamBuf.slice(0, cut);
      ttsStreamBuf = ttsStreamBuf.slice(cut);
      enqueueSentence(chunk);
      continue;
    }
    if (ttsStreamBuf.length > 240) {
      const commaIdx = ttsStreamBuf.lastIndexOf(', ', 200);
      const hardCut = commaIdx > 80 ? commaIdx + 2 : ttsStreamBuf.lastIndexOf(' ', 200);
      if (hardCut > 40) {
        const chunk = ttsStreamBuf.slice(0, hardCut);
        ttsStreamBuf = ttsStreamBuf.slice(hardCut);
        enqueueSentence(chunk);
        continue;
      }
    }
    break;
  }
}

function flushTtsStream(fullText) {
  if (ttsStreamBuf.trim()) {
    enqueueSentence(ttsStreamBuf);
    ttsStreamBuf = '';
  } else if (!ttsStreamUsed && fullText) {
    enqueueSentence(fullText);
  }
}

function outTextOrBody(body, fallback) {
  return (body && (body.innerText || body.textContent)) || fallback || '';
}

function stripForSpeech(raw) {
  return String(raw || '')
    .replace(/```[\s\S]*?```/g, ' blok kode dilewati. ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]+\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\$\s*\\(?:rightarrow|Rightarrow)\s*\$/g, ' lalu ')
    .replace(/\$\s*\\leftarrow\s*\$/g, ' dari ')
    .replace(/\$\s*\\leftrightarrow\s*\$/g, ' bolak balik ')
    .replace(/\$\s*\\times\s*\$/g, ' kali ')
    .replace(/\$\s*\\approx\s*\$/g, ' sekitar ')
    .replace(/[→⇒]/g, ' lalu ')
    .replace(/[←]/g, ' dari ')
    .replace(/^#{1,6}\s+/gm, '')
    // Ubah bullet list & angka urutan ("1. ") jadi koma agar TTS tidak berhenti seperti akhir kalimat
    .replace(/^\s*[-*•·+]\s+/gm, ', ')
    .replace(/^\s*(\d{1,2})[.)]\s+/gm, '$1, ')
    .replace(/(\n|\s)(\d{1,2})\.\s+/g, '$1$2, ')
    // Haluskan tanda baca/simbol yang bikin jeda panjang
    .replace(/:\s+/g, ', ')
    .replace(/[—–|]/g, ', ')
    .replace(/[•·]/g, ', ')
    .replace(/[()\[\]{}]/g, ', ')
    .replace(/[*_~>"“”'‘’]+/g, ' ')
    .replace(/\s*,\s*/g, ', ')
    .replace(/(?:,\s*){2,}/g, ', ')
    .replace(/\.\s*,/g, '.')
    .replace(/,\s*\./g, '.')
    .replace(/^\s*,\s*/, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function setTtsBtnIdle(btn) {
  if (!btn) return;
  btn.textContent = '🔊';
  btn.title = 'Bacakan jawaban';
}

function stopSpeech() {
  if (hasNativeTts() && typeof window.MnemosVoice.stopSpeak === 'function') {
    try { window.MnemosVoice.stopSpeak(); } catch {}
  }
  if ('speechSynthesis' in window) {
    try { window.speechSynthesis.cancel(); } catch {}
  }
  setTtsBtnIdle(activeTtsBtn);
  activeTtsBtn = null;
}

function speakText(raw, btn) {
  const text = stripForSpeech(raw);
  if (!text) return;
  if (btn && activeTtsBtn === btn) {
    stopSpeech();
    return;
  }
  stopSpeech();
  const prefs = getVoicePrefs();
  if (btn) {
    activeTtsBtn = btn;
    btn.textContent = '⏹';
    btn.title = 'Hentikan suara';
  }
  if (hasNativeTts()) {
    try {
      if (prefs.voice && typeof window.MnemosVoice.setVoice === 'function') {
        window.MnemosVoice.setVoice(prefs.voice);
      }
      window.MnemosVoice.speak(text, prefs.lang, prefs.rate, prefs.pitch);
    } catch {}
    return;
  }
  if ('speechSynthesis' in window) {
    const u = new SpeechSynthesisUtterance(text);
    u.lang = prefs.lang;
    u.rate = prefs.rate;
    u.pitch = prefs.pitch;
    u.onend = () => { if (activeTtsBtn === btn) { setTtsBtnIdle(btn); activeTtsBtn = null; } };
    u.onerror = () => { if (activeTtsBtn === btn) { setTtsBtnIdle(btn); activeTtsBtn = null; } };
    window.speechSynthesis.speak(u);
  }
}

function createTtsBtn(getText) {
  if (!canTts()) return null;
  const b = document.createElement('button');
  b.className = 'copy-btn tts-btn';
  b.textContent = '🔊';
  b.title = 'Bacakan jawaban';
  b.setAttribute('aria-label', 'Bacakan jawaban');
  b.onclick = () => speakText(getText(), b);
  return b;
}

function syncVoiceModeUi(on) {
  const pill = document.getElementById('voiceModeBtn');
  if (pill) {
    pill.textContent = on ? '🔊 ON' : '🔇 OFF';
    pill.classList.toggle('active', Boolean(on));
  }
  const sel = document.getElementById('voiceModeSel');
  if (sel) sel.value = on ? '1' : '0';
}

function toggleVoiceMode() {
  const cur = getVoicePrefs().voiceMode;
  saveVoicePrefs({ voiceMode: !cur });
  if (cur) stopSpeech();
}

function insertTranscript(text, fromVoice = true) {
  const t = String(text || '').trim();
  if (!t) return;
  const input = document.getElementById('input');
  if (!input) return;
  const cur = input.value.trim();
  input.value = cur ? `${cur} ${t}` : t;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.focus();
  if (fromVoice && getVoicePrefs().voiceMode && !activeAbort) {
    setTimeout(() => {
      if (!activeAbort && input.value.trim()) sendOrStop();
    }, 80);
  }
}

function setMicListening(on) {
  const mic = document.getElementById('micBtn');
  if (mic) mic.classList.toggle('listening', Boolean(on));
}

function startVoiceInput() {
  const prefs = getVoicePrefs();
  if (hasNativeVoice()) {
    try {
      window.MnemosVoice.listen(prefs.lang);
    } catch {
      const bar = document.getElementById('compassBar');
      if (bar) bar.textContent = 'Gagal membuka dialog suara.';
    }
    return;
  }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  if (webRecognition) {
    try { webRecognition.stop(); } catch {}
    webRecognition = null;
    setMicListening(false);
    return;
  }
  const rec = new SR();
  rec.lang = prefs.lang;
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  webRecognition = rec;
  setMicListening(true);
  rec.onresult = (e) => {
    const spoken = e.results && e.results[0] && e.results[0][0] ? e.results[0][0].transcript : '';
    insertTranscript(spoken);
  };
  rec.onerror = () => {
    setMicListening(false);
    webRecognition = null;
  };
  rec.onend = () => {
    setMicListening(false);
    webRecognition = null;
  };
  rec.start();
}

function renderVoiceSettingsHtml() {
  if (!canTts() && !hasNativeVoice() && !hasWebSpeech()) return '';
  const p = getVoicePrefs();
  return `
    <div class="voice-section" style="margin-top:14px; padding-top:12px; border-top:1px solid var(--border);">
      <div class="section-label">Pengaturan Suara</div>
      <div class="field">
        <label>Karakter suara (${esc(p.lang)})</label>
        <select id="voiceNameSel" onchange="saveVoicePrefs({ voice: this.value })">
          <option value="">Default sistem</option>
        </select>
      </div>
      <div class="field">
        <label>Nada: <span id="voicePitchVal">${p.pitch.toFixed(2)}</span></label>
        <input id="voicePitch" type="range" min="0.8" max="1.2" step="0.05" value="${p.pitch}"
          oninput="document.getElementById('voicePitchVal').textContent = Number(this.value).toFixed(2); saveVoicePrefs({ pitch: Number(this.value) })" />
      </div>
      <div class="field">
        <label>Mode Voice otomatis (kirim suara + baca jawaban)</label>
        <select id="voiceModeSel" onchange="saveVoicePrefs({ voiceMode: this.value === '1' })">
          <option value="0" ${!p.voiceMode ? 'selected' : ''}>OFF (periksa teks &amp; tombol 🔊 manual)</option>
          <option value="1" ${p.voiceMode ? 'selected' : ''}>ON (langsung kirim &amp; otomatis bicara)</option>
        </select>
      </div>
      <div class="row-inline">
        <button onclick="speakText('Halo Partner, suara SOLUS siap digunakan.', null)">Uji Suara</button>
        <button onclick="stopSpeech()">Stop</button>
      </div>
    </div>
  `;
}

function populateVoiceOptions() {
  const sel = document.getElementById('voiceNameSel');
  if (!sel) return;
  const prefs = getVoicePrefs();
  let items = [];
  if (hasNativeTts() && typeof window.MnemosVoice.listVoices === 'function') {
    try {
      items = JSON.parse(window.MnemosVoice.listVoices(prefs.lang) || '[]');
    } catch { items = []; }
  } else if ('speechSynthesis' in window) {
    try {
      const prefix = prefs.lang.toLowerCase().split('-')[0];
      items = (window.speechSynthesis.getVoices() || [])
        .filter(v => String(v.lang || '').toLowerCase().startsWith(prefix))
        .map(v => ({ name: v.name, locale: v.lang, network: false }));
    } catch { items = []; }
  }
  sel.innerHTML = '<option value="">Default sistem</option>';
  items.forEach(v => {
    const opt = document.createElement('option');
    opt.value = v.name || '';
    opt.textContent = `${v.name || 'Suara'} (${v.locale || ''}${v.network ? ', online' : ''})`;
    if (opt.value === prefs.voice) opt.selected = true;
    sel.appendChild(opt);
  });
}

function initVoice() {
  const mic = document.getElementById('micBtn');
  if (mic) {
    let show = false;
    if (hasNativeVoice()) {
      try { show = Boolean(window.MnemosVoice.available()); } catch { show = true; }
    } else if (hasWebSpeech()) {
      show = true;
    }
    mic.style.display = show ? '' : 'none';
  }
  const pill = document.getElementById('voiceModeBtn');
  if (pill) {
    pill.style.display = (canTts() || hasNativeVoice() || hasWebSpeech()) ? '' : 'none';
    syncVoiceModeUi(getVoicePrefs().voiceMode);
  }
  if (hasNativeTts()) {
    const prefs = getVoicePrefs();
    if (prefs.voice && typeof window.MnemosVoice.setVoice === 'function') {
      try { window.MnemosVoice.setVoice(prefs.voice); } catch {}
    }
  }
  loadVoicePrefsFromServer();
  window.__mnemosVoiceEvent = (ev) => {
    if (!ev || !ev.type) return;
    if (ev.type === 'result' && ev.text) {
      insertTranscript(ev.text);
    } else if (ev.type === 'tts_ready') {
      populateVoiceOptions();
    } else if (ev.type === 'error' && ev.text) {
      const bar = document.getElementById('compassBar');
      if (bar) bar.textContent = ev.text;
    }
  };
}

initVoice();
