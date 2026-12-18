"""Pure-Python offline Web UI & SSE API server for CYHOEDDUSS-SOLUS."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import uuid
import webbrowser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

import httpx

from solus import __version__
from solus.config import DEFAULT_PERSONA_PROMPT, MODEL_CATALOG, SolusConfig, find_catalog_model
from solus.memory import MemoryStore
from solus.runtime import LlamaServerError, LlamaServerManager, LocalLLMClient
from solus.runtime.network import generate_pin, get_network_status, make_remote_http_client, tailscale_down, tailscale_up
import hashlib
from solus.session import ContextBuilder, SessionCompass, update_compass_and_memories
from solus.session.compass import extract_auto_memory_fact
from solus.tools import DailyToolset, detect_needed_tools, parse_tool_call
from solus.tools.daily import (
    extract_explicit_calc,
    extract_explicit_daily_action,
    extract_explicit_memory_save,
    extract_explicit_note_add,
    extract_explicit_reminder_add,
    is_note_list_query,
    is_reminder_list_query,
)

HTML_PAGE = r"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, interactive-widget=resizes-content" />
  <title>CYHOEDDUSS-SOLUS</title>
  <style>
    :root {
      --bg: #0c0a08;
      --panel: #15120e;
      --panel-2: #1e1913;
      --border: #2e261d;
      --text: #f3ede4;
      --muted: #a69885;
      --gold: #f59e0b;
      --gold-bright: #fbbf24;
      --bronze: #b45309;
      --gold-soft: rgba(245, 158, 11, 0.14);
      --ok: #22c55e;
      --warn: #f59e0b;
      --danger: #ef4444;
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0; padding: 0; background: var(--bg); color: var(--text);
      font-family: system-ui, -apple-system, Segoe UI, sans-serif;
      height: 100dvh; display: flex; flex-direction: column; overflow: hidden;
    }
    header {
      background: linear-gradient(180deg, #1a1510 0%, var(--panel) 100%);
      border-bottom: 1px solid var(--border);
      padding: 10px 12px 8px;
      display: flex; flex-direction: column; gap: 6px;
      flex-shrink: 0;
    }
    .header-top {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
    }
    .brand {
      display: flex; align-items: center; gap: 8px; min-width: 0;
    }
    .brand-title {
      font-weight: 700; font-size: 15px; letter-spacing: 0.5px;
      color: var(--gold-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .brand-mark {
      display: grid; place-items: center; width: 30px; height: 30px;
      border-radius: 9px; background: var(--gold); color: #0B0905;
      font-weight: 800; font-size: 17px; flex-shrink: 0;
    }
    .header-sub {
      display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: var(--muted);
      overflow-x: auto; scrollbar-width: none; white-space: nowrap;
    }
    .header-sub::-webkit-scrollbar { display: none; }
    .mem-badge { display:inline-block; font-size:10.5px; padding:1px 6px; border-radius:999px; background:rgba(212,163,89,0.16); color:var(--gold-bright); border:1px solid rgba(212,163,89,0.35); margin-right:6px; vertical-align:middle; }
    .pill {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 2px 8px; border-radius: 999px;
      background: var(--panel-2); border: 1px solid var(--border); flex-shrink: 0;
    }
    .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--warn); }
    .dot.on { background: var(--ok); box-shadow: 0 0 6px rgba(34,197,94,0.6); }
    button {
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 10px; cursor: pointer; font-size: 12.5px;
      transition: border-color 0.15s ease, background 0.15s ease;
    }
    button:hover { border-color: var(--gold); }
    button.primary {
      background: linear-gradient(135deg, var(--gold) 0%, var(--bronze) 100%);
      color: #120e0a; border-color: var(--gold); font-weight: 700;
    }
    button.danger {
      border-color: rgba(239, 68, 68, 0.45); color: #fca5a5;
      padding: 5px 10px; font-size: 12px; flex-shrink: 0;
    }
    body.zen-fs .header-sub, body.zen-fs .compass-bar { display: none; }
    .icon-btn {
      padding: 5px 9px; font-size: 15px; line-height: 1; flex-shrink: 0;
    }
    .main { flex: 1; display: flex; position: relative; overflow: hidden; }
    .backdrop {
      display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.55); z-index: 15;
    }
    .backdrop.show { display: block; }
    aside {
      width: 285px; background: var(--panel); border-right: 1px solid var(--border);
      display: flex; flex-direction: column; transition: transform 0.22s ease; z-index: 20;
    }
    @media (max-width: 780px) {
      aside { position: absolute; top: 0; bottom: 0; left: 0; transform: translateX(-100%); }
      aside.open { transform: translateX(0); box-shadow: 8px 0 28px rgba(0,0,0,0.65); }
    }
    .side-tabs { display: flex; flex-wrap: wrap; border-bottom: 1px solid var(--border); background: #120f0b; }
    .side-tabs button {
      flex: 1 1 33.3%; border: none; border-radius: 0; padding: 9px 4px;
      background: transparent; color: var(--muted); font-size: 12px; font-weight: 600;
    }
    .side-tabs button.active { color: var(--gold-bright); border-bottom: 2px solid var(--gold); }
    .side-body { flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
    .item-card {
      padding: 9px 10px; border-radius: 9px; background: var(--panel-2);
      border: 1px solid var(--border); font-size: 13px;
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
    }
    .item-card.active { border-color: var(--gold); background: rgba(245, 158, 11, 0.08); }
    .item-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
    .chat-wrap { flex: 1; display: flex; flex-direction: column; overflow: hidden; min-width: 0; }
    .compass-bar {
      padding: 6px 12px; font-size: 11.5px; color: var(--muted);
      background: rgba(21, 18, 14, 0.85); border-bottom: 1px solid var(--border);
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .messages { flex: 1; overflow-y: auto; padding: 14px 12px; display: flex; flex-direction: column; gap: 12px; }
    .msg {
      max-width: 88%; padding: 10px 13px; border-radius: 13px;
      line-height: 1.52; font-size: 14px; position: relative; word-wrap: break-word;
    }
    .msg.user {
      align-self: flex-end;
      background: linear-gradient(135deg, rgba(245, 158, 11, 0.18), rgba(180, 83, 9, 0.16));
      border: 1px solid rgba(245, 158, 11, 0.4);
    }
    .msg.assistant {
      align-self: flex-start; background: var(--panel); border: 1px solid var(--border);
    }
    .msg-actions {
      display: flex; justify-content: flex-end; margin-top: 6px;
    }
    .copy-btn {
      font-size: 11px; padding: 2px 8px; color: var(--muted);
      background: transparent; border: 1px solid var(--border); border-radius: 6px;
    }
    .copy-btn:hover { color: var(--gold-bright); border-color: var(--gold); }
    .chip-row { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 6px; }
    .tool-note { margin-top: 6px; font-size: 11px; color: var(--gold-bright); opacity: 0.9; }
    .tool-chip {
      font-size: 11px; padding: 2px 8px; border-radius: 999px;
      background: var(--gold-soft); color: var(--gold-bright); border: 1px solid rgba(245,158,11,0.35);
    }
    .composer {
      padding: 10px 12px; background: var(--panel); border-top: 1px solid var(--border);
      display: flex; gap: 8px; align-items: flex-end; flex-shrink: 0;
    }
    textarea {
      flex: 1; resize: none; background: var(--panel-2); color: var(--text);
      border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px;
      font-family: inherit; font-size: 14px; min-height: 42px; max-height: 130px; outline: none;
    }
    textarea:focus { border-color: var(--gold); }
    pre {
      background: #090806; border: 1px solid var(--border);
      padding: 9px; border-radius: 8px; overflow-x: auto; margin: 6px 0;
    }
    code { font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12.5px; color: var(--gold-bright); }
    pre code { color: var(--text); }
    ul { margin: 4px 0 4px 18px; padding: 0; }
  </style>
</head>
<body>
  <header>
    <div class="header-top">
      <div class="brand">
        <button class="icon-btn" onclick="toggleSidebar()" aria-label="Menu">☰</button>
        <div class="brand-mark">C</div>
        <span class="brand-title">CYHOEDDUSS-SOLUS</span>
      </div>
      <div style="display:flex;gap:6px;align-items:center;flex-shrink:0;"><button id="fsBtn" class="icon-btn" onclick="toggleFullscreen()" title="Layar Penuh" aria-label="Fullscreen">⛶</button><button class="danger" onclick="shutdownServer()">Keluar</button></div>
    </div>
    <div class="header-sub">
      <span class="pill"><span id="srvDot" class="dot"></span><span id="srvText">...</span></span>
      <span class="pill" id="modelPill">model: -</span>
      <span class="pill" id="tpsPill">0 tok/s</span>
    </div>
  </header>
  <div id="backdrop" class="backdrop" onclick="toggleSidebar(false)"></div>
  <div class="main">
    <aside id="sidebar">
      <div class="side-tabs">
        <button class="active" onclick="switchTab('sessions', this)">Sesi</button>
        <button onclick="switchTab('daily', this)">Harian</button>
        <button onclick="switchTab('memories', this)">Memori</button>
        <button onclick="switchTab('persona', this)">Persona</button>
        <button onclick="switchTab('models', this)">Model</button>
        <button onclick="switchTab('network', this)">Jaringan</button>
      </div>
      <div id="sideBody" class="side-body"></div>
    </aside>
    <div class="chat-wrap">
      <div id="compassBar" class="compass-bar">Topik: siap mengobrol</div>
      <div id="messages" class="messages"></div>
      <div class="composer">
        <textarea id="input" rows="1" placeholder="Tulis pesan ke SOLUS..." onkeydown="onKey(event)"></textarea>
        <button id="sendBtn" class="primary" onclick="send()">Kirim</button>
      </div>
    </div>
  </div>
<script>
let currentSession = null;
let currentTab = 'sessions';

function _fsEl(){return document.fullscreenElement||document.webkitFullscreenElement||null;}
function _syncFsBtn(){const b=document.getElementById('fsBtn');if(b)b.textContent=(Boolean(_fsEl())||document.body.classList.contains('zen-fs'))?'🗗':'⛶';}
async function toggleFullscreen(){
  const el=document.documentElement;
  try{
    if(!_fsEl()){
      const req=el.requestFullscreen||el.webkitRequestFullscreen||document.body.requestFullscreen||document.body.webkitRequestFullscreen;
      const target=(el.requestFullscreen||el.webkitRequestFullscreen)?el:document.body;
      if(req){try{const r=req.call(target,{navigationUI:'hide'});if(r&&r.then)await r;}catch(_){const r2=req.call(target);if(r2&&r2.then)await r2;}}
      if(!_fsEl())document.body.classList.toggle('zen-fs');
    }else{
      const ex=document.exitFullscreen||document.webkitExitFullscreen;
      if(ex){const r=ex.call(document);if(r&&r.then)await r;}
      document.body.classList.remove('zen-fs');
    }
  }catch(_){document.body.classList.toggle('zen-fs');}
  _syncFsBtn();
}
document.addEventListener('fullscreenchange',_syncFsBtn);
document.addEventListener('webkitfullscreenchange',_syncFsBtn);
function toggleSidebar(force) {
  const sb = document.getElementById('sidebar');
  const bd = document.getElementById('backdrop');
  const open = typeof force === 'boolean' ? force : !sb.classList.contains('open');
  sb.classList.toggle('open', open);
  bd.classList.toggle('show', open);
}

function escapeHtml(s) {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function renderMarkdown(text) {
  let h = escapeHtml(text);
  h = h.replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>');
  h = h.replace(/`([^`]+)`/g, '<code>$1</code>');
  h = h.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  h = h.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  h = h.replace(/(?:^|\n)- ([^\n]+)/g, '\n• $1');
  h = h.replace(/(?:^|\n)(✓ [^\n]+)/g, '<div class="tool-note">$1</div>');
  h = h.replace(/\n/g, '<br>');
  return h;
}

function appendMsg(role, text, tools=[]) {
  const box = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg ' + role;
  if (tools.length) {
    const row = document.createElement('div');
    row.className = 'chip-row';
    tools.forEach(t => {
      const c = document.createElement('span');
      c.className = 'tool-chip';
      c.textContent = '⚙ ' + t.tool_name + ': ' + t.result;
      row.appendChild(c);
    });
    div.appendChild(row);
  }
  const body = document.createElement('div');
  body.className = 'msg-body';
  body.innerHTML = renderMarkdown(text);
  div.appendChild(body);

  if (role === 'assistant') {
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const copyBtn = document.createElement('button');
    copyBtn.className = 'copy-btn';
    copyBtn.textContent = 'Salin';
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(body.innerText);
        copyBtn.textContent = 'Tersalin ✓';
        setTimeout(() => copyBtn.textContent = 'Salin', 1500);
      } catch (_) {}
    };
    actions.appendChild(copyBtn);
    div.appendChild(actions);
  }

  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return body;
}

async function shutdownServer() {
  if (!confirm('Matikan server SOLUS & bebaskan RAM sekarang?')) return;
  try { await fetch('/api/shutdown', {method: 'POST'}); } catch (_) {}
  document.body.innerHTML = '<div style="margin:auto;text-align:center;padding:24px;"><h2 style="color:#fbbf24;">SOLUS Dimatikan</h2><p style="color:#a69885;">Server lokal dan model sudah ditutup dengan aman. Tab ini boleh ditutup.</p></div>';
}

async function refreshStatus() {
  const r = await fetch('/api/status');
  const d = await r.json();
  document.getElementById('srvDot').className = 'dot' + (d.healthy ? ' on' : '');
  const prefix = d.remote_mode === 'client' ? 'REMOTE ' : (d.remote_mode === 'server' ? 'SERVER ' : '');
  document.getElementById('srvText').textContent = prefix + (d.healthy ? 'ONLINE' : 'OFFLINE');
  document.getElementById('modelPill').textContent = d.active_model || d.default_model;
}

async function loadSessions() {
  const r = await fetch('/api/sessions');
  const d = await r.json();
  if (!currentSession && d.sessions.length) {
    currentSession = d.sessions[0].session_id;
  }
  if (!currentSession) {
    await newSession();
    return;
  }
  if (currentTab === 'sessions') {
    const body = document.getElementById('sideBody');
    body.innerHTML = '<button class="primary" onclick="newSession()">+ Sesi Baru</button>';
    d.sessions.forEach(s => {
      const card = document.createElement('div');
      card.className = 'item-card' + (s.session_id === currentSession ? ' active' : '');
      const title = document.createElement('span');
      title.className = 'item-title';
      title.textContent = s.title;
      title.onclick = () => { selectSession(s.session_id); toggleSidebar(false); };
      const ren = document.createElement('button');
      ren.textContent = '✎';
      ren.onclick = async () => {
        const next = prompt('Ganti judul sesi:', s.title);
        if (next) {
          await fetch('/api/sessions/rename', {
            method: 'POST', headers: {'Content-Type':'application/json'},
            body: JSON.stringify({session_id: s.session_id, title: next})
          });
          loadSessions();
        }
      };
      const del = document.createElement('button');
      del.textContent = '🗑'; del.title = 'Hapus sesi';
      del.onclick = async () => {
        if (!confirm('Hapus sesi "' + s.title + '"?')) return;
        await fetch('/api/sessions/delete', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:s.session_id})});
        if (currentSession === s.session_id) currentSession = null;
        loadSessions();
      };
      card.appendChild(title); card.appendChild(ren); card.appendChild(del); body.appendChild(card);
    });
  }
  await loadMessages();
}

async function newSession() {
  const r = await fetch('/api/sessions', {method: 'POST'});
  const d = await r.json();
  currentSession = d.session_id;
  await loadSessions();
}

async function selectSession(id) {
  currentSession = id;
  await loadSessions();
}

async function loadMessages() {
  if (!currentSession) return;
  const r = await fetch('/api/messages?session_id=' + encodeURIComponent(currentSession));
  const d = await r.json();
  const box = document.getElementById('messages');
  box.innerHTML = '';
  d.messages.forEach(m => appendMsg(m.role, m.content));
  const c = d.compass || {};
  document.getElementById('compassBar').textContent = c.topic
    ? 'Topik: ' + c.topic + (c.open_thread ? ' · Fokus: ' + c.open_thread : '')
    : 'Topik: siap mengobrol';
}

async function switchTab(tab, btn) {
  currentTab = tab;
  document.querySelectorAll('.side-tabs button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  const body = document.getElementById('sideBody');
  body.innerHTML = '';
  if (tab === 'sessions') return loadSessions();
  if (tab === 'daily') {
    const nb=document.createElement('div'); nb.style.cssText='display:flex;gap:6px;margin-bottom:4px;';
    const ni=document.createElement('input'); ni.placeholder='Tambah catatan baru...'; ni.style.cssText='flex:1;min-width:0;background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12.5px;';
    const nbt=document.createElement('button'); nbt.className='primary'; nbt.textContent='+';
    nbt.onclick=async()=>{const c=ni.value.trim();if(!c)return;await fetch('/api/daily/notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:c})});switchTab('daily',btn);};
    nb.appendChild(ni); nb.appendChild(nbt); body.appendChild(nb);
    const rb=document.createElement('div'); rb.style.cssText='display:flex;flex-direction:column;gap:6px;margin-bottom:6px;';
    const ri=document.createElement('input'); ri.placeholder='Pengingat baru...'; ri.style.cssText='background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12.5px;';
    const rr=document.createElement('div'); rr.style.cssText='display:flex;gap:6px;';
    const di=document.createElement('input'); di.placeholder='Waktu (opsional)'; di.style.cssText='flex:1;min-width:0;background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:6px 9px;font-size:12px;';
    const rbt=document.createElement('button'); rbt.className='primary'; rbt.textContent='+ Pengingat';
    rbt.onclick=async()=>{const c=ri.value.trim();if(!c)return;await fetch('/api/daily/reminders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:c,due_at:di.value.trim()})});switchTab('daily',btn);};
    rr.appendChild(di); rr.appendChild(rbt); rb.appendChild(ri); rb.appendChild(rr); body.appendChild(rb);
    const r=await fetch('/api/daily'); const d=await r.json();
    const h1=document.createElement('strong'); h1.textContent='Catatan Harian'; body.appendChild(h1);
    if(!d.notes.length){const emp=document.createElement('div');emp.className='item-card';emp.textContent='Belum ada catatan';body.appendChild(emp);}
    d.notes.forEach(n=>{const el=document.createElement('div');el.className='item-card';const t=document.createElement('span');t.style.flex='1';t.textContent='#'+n.id+' '+n.content+(n.done?' (selesai)':'');if(n.done){t.style.textDecoration='line-through';t.style.opacity='0.55';}el.appendChild(t);if(!n.done){const dn=document.createElement('button');dn.textContent='✓';dn.title='Tandai selesai';dn.onclick=async()=>{await fetch('/api/daily/notes/done',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:n.id})});switchTab('daily',btn);};el.appendChild(dn);}const ed=document.createElement('button');ed.textContent='✎';ed.title='Edit catatan';ed.onclick=async()=>{const nc=prompt('Edit catatan:',n.content);if(!nc||!nc.trim())return;await fetch('/api/daily/notes/update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:n.id,content:nc.trim()})});switchTab('daily',btn);};const dl=document.createElement('button');dl.textContent='🗑';dl.title='Hapus catatan';dl.onclick=async()=>{if(!confirm('Hapus catatan ini?'))return;await fetch('/api/daily/notes/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:n.id})});switchTab('daily',btn);};el.appendChild(ed);el.appendChild(dl);body.appendChild(el);});
    const h2=document.createElement('strong'); h2.textContent='Pengingat'; body.appendChild(h2);
    if(!d.reminders.length){const emp=document.createElement('div');emp.className='item-card';emp.textContent='Belum ada pengingat';body.appendChild(emp);}
    d.reminders.forEach(rm=>{const el=document.createElement('div');el.className='item-card';const t=document.createElement('span');t.style.flex='1';t.textContent='#'+rm.id+' '+rm.content+(rm.due_at?' ['+rm.due_at+']':'')+(rm.done?' (selesai)':'');if(rm.done){t.style.textDecoration='line-through';t.style.opacity='0.55';}el.appendChild(t);if(!rm.done){const dn=document.createElement('button');dn.textContent='✓';dn.title='Tandai selesai';dn.onclick=async()=>{await fetch('/api/daily/reminders/done',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:rm.id})});switchTab('daily',btn);};el.appendChild(dn);}const ed=document.createElement('button');ed.textContent='✎';ed.title='Edit pengingat';ed.onclick=async()=>{const nc=prompt('Edit pengingat:',rm.content);if(!nc||!nc.trim())return;const nd=prompt('Waktu (opsional):',rm.due_at||'');if(nd===null)return;await fetch('/api/daily/reminders/update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:rm.id,content:nc.trim(),due_at:nd.trim()})});switchTab('daily',btn);};const dl=document.createElement('button');dl.textContent='🗑';dl.title='Hapus pengingat';dl.onclick=async()=>{if(!confirm('Hapus pengingat ini?'))return;await fetch('/api/daily/reminders/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:rm.id})});switchTab('daily',btn);};el.appendChild(ed);el.appendChild(dl);body.appendChild(el);});
  }
  if (tab === 'memories') {
    const ab = document.createElement('div'); ab.style.cssText = 'display:flex;flex-direction:column;gap:6px;margin-bottom:4px;';
    const cs = document.createElement('select'); cs.style.cssText = 'background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:6px;font-size:12px;';
    [['personal','Pribadi (personal)'],['preference','Preferensi (preference)'],['work','Pekerjaan (work)'],['profile','Profil (profile)']].forEach(([v,l])=>{const o=document.createElement('option');o.value=v;o.textContent=l;cs.appendChild(o);});
    const mi = document.createElement('input'); mi.placeholder = 'Tulis fakta baru tentang kamu...'; mi.style.cssText = 'background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12.5px;';
    const sb = document.createElement('button'); sb.className = 'primary'; sb.textContent = '+ Simpan Memori';
    sb.onclick = async () => { const c = mi.value.trim(); if (!c) return; await fetch('/api/memories',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({category:cs.value,content:c})}); switchTab('memories',btn); };
    ab.appendChild(cs); ab.appendChild(mi); ab.appendChild(sb); body.appendChild(ab);
    const r = await fetch('/api/memories'); const d = await r.json();
    const hdr = document.createElement('div'); hdr.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:6px;';
    const h = document.createElement('strong'); h.textContent = 'Memori Pemilik (' + d.memories.length + ')'; hdr.appendChild(h);
    const dedupBtn = document.createElement('button'); dedupBtn.textContent = 'Rapikan'; dedupBtn.title = 'Hapus memori duplikat'; dedupBtn.style.cssText = 'padding:3px 8px;font-size:11.5px;';
    dedupBtn.onclick = async () => {
      const res = await fetch('/api/memories/dedup', {method:'POST'});
      const info = await res.json();
      showToast(info.removed > 0 ? info.removed + ' duplikat dirapikan' : 'Memori sudah rapi');
      switchTab('memories', btn);
    };
    hdr.appendChild(dedupBtn); body.appendChild(hdr);
    if (!d.memories.length) { const emp = document.createElement('div'); emp.className = 'item-card'; emp.textContent = 'Belum ada memori tersimpan'; body.appendChild(emp); }
    d.memories.forEach(m => {
      const el = document.createElement('div'); el.className = 'item-card';
      const t = document.createElement('span'); t.style.flex = '1';
      const bg = document.createElement('span'); bg.className = 'mem-badge'; bg.textContent = m.category;
      t.appendChild(bg); t.appendChild(document.createTextNode(m.content));
      const ed = document.createElement('button'); ed.textContent = '✎'; ed.title = 'Edit memori';
      ed.onclick = async () => { const nc = prompt('Edit memori:', m.content); if (!nc || !nc.trim()) return; await fetch('/api/memories/update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:m.id,content:nc.trim()})}); switchTab('memories',btn); };
      const dl = document.createElement('button'); dl.textContent = '🗑'; dl.title = 'Hapus memori';
      dl.onclick = async () => { if (!confirm('Hapus memori ini?')) return; await fetch('/api/memories/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:m.id})}); switchTab('memories',btn); };
      el.appendChild(t); el.appendChild(ed); el.appendChild(dl); body.appendChild(el);
    });
  }
  if (tab === 'network') {
    const res = await fetch('/api/network/status');
    const st = await res.json();
    const rem = st.remote || {};
    const net = st.network || {};
    const port = st.web_port || 8765;

    const info = document.createElement('div'); info.className = 'item-card'; info.style.flexDirection = 'column'; info.style.alignItems = 'stretch';
    const modeLabel = rem.mode === 'client' ? 'Mode Client (Terhubung ke Server)' : (rem.mode === 'server' ? 'Mode Server (Siap Menerima)' : 'Mode Lokal');
    info.innerHTML = '<strong>Status: ' + modeLabel + '</strong>'
      + '<div style="font-size:11.5px;color:var(--muted);margin-top:4px;">Tailscale: '
      + (net.tailscale_connected ? ('Aktif (' + net.tailscale_ip + ')') : (net.tailscale_installed ? 'Terpasang (Nonaktif)' : 'Belum terpasang'))
      + (net.lan_ip ? (' · LAN: ' + net.lan_ip) : '') + '</div>';
    if (net.tailscale_installed) {
      const trow = document.createElement('div'); trow.style.cssText = 'display:flex;gap:6px;margin-top:8px;';
      const tbtn = document.createElement('button');
      tbtn.textContent = net.tailscale_connected ? 'Matikan Tailscale' : 'Nyalakan Tailscale';
      tbtn.onclick = async () => {
        tbtn.disabled = true; tbtn.textContent = 'Memproses...';
        const r2 = await fetch('/api/network/tailscale', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action: net.tailscale_connected ? 'down' : 'up'})});
        const d2 = await r2.json(); alert(d2.message || (d2.ok ? 'Berhasil' : 'Gagal')); switchTab('network', btn);
      };
      trow.appendChild(tbtn); info.appendChild(trow);
    }
    body.appendChild(info);

    const srvCard = document.createElement('div'); srvCard.className = 'item-card'; srvCard.style.flexDirection = 'column'; srvCard.style.alignItems = 'stretch';
    const srvTitle = document.createElement('strong'); srvTitle.textContent = 'HP Rumah (Mode Server)'; srvCard.appendChild(srvTitle);
    if (rem.mode === 'server') {
      const hostIp = net.tailscale_ip || net.lan_ip || '127.0.0.1';
      const srvUrl = 'http://' + hostIp + ':' + port;
      const meta = document.createElement('div'); meta.style.cssText = 'font-size:12px;color:var(--gold-bright);margin:6px 0;word-break:break-all;';
      meta.textContent = 'Alamat: ' + srvUrl + ' | PIN: ' + (rem.server_pin || '-');
      srvCard.appendChild(meta);
      const offBtn = document.createElement('button'); offBtn.className = 'danger'; offBtn.textContent = 'Matikan Mode Server';
      offBtn.onclick = async () => {
        await fetch('/api/network/server', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enable:false})});
        await refreshStatus(); switchTab('network', btn);
      };
      srvCard.appendChild(offBtn);
    } else {
      const onBtn = document.createElement('button'); onBtn.className = 'primary'; onBtn.style.marginTop = '6px'; onBtn.textContent = 'Aktifkan Mode Server';
      onBtn.onclick = async () => {
        onBtn.disabled = true; onBtn.textContent = 'Mengaktifkan...';
        const r2 = await fetch('/api/network/server', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enable:true,use_tailscale:true})});
        const d2 = await r2.json();
        if (!d2.ok && d2.error) alert(d2.error);
        await refreshStatus(); switchTab('network', btn);
      };
      srvCard.appendChild(onBtn);
    }
    body.appendChild(srvCard);

    const cliCard = document.createElement('div'); cliCard.className = 'item-card'; cliCard.style.flexDirection = 'column'; cliCard.style.alignItems = 'stretch';
    const cliTitle = document.createElement('strong'); cliTitle.textContent = 'HP Keluar (Mode Client)'; cliCard.appendChild(cliTitle);
    if (rem.mode === 'client') {
      const cm = document.createElement('div'); cm.style.cssText = 'font-size:12px;color:var(--gold-bright);margin:6px 0;word-break:break-all;';
      cm.textContent = 'Terhubung ke: ' + rem.client_url + ' (Qwen lokal dimatikan)';
      cliCard.appendChild(cm);
      const discBtn = document.createElement('button'); discBtn.className = 'danger'; discBtn.textContent = 'Putuskan & Kembali ke Lokal';
      discBtn.onclick = async () => {
        discBtn.disabled = true; discBtn.textContent = 'Memutuskan...';
        await fetch('/api/network/disconnect', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({stop_tailscale:false})});
        await refreshStatus(); currentSession = null; await loadSessions(); switchTab('network', btn);
      };
      cliCard.appendChild(discBtn);
    } else {
      const uIn = document.createElement('input'); uIn.placeholder = 'Alamat Server (cth: http://100.x.y.z:8765)'; uIn.value = rem.client_url || '';
      uIn.style.cssText = 'margin-top:6px;background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12px;';
      const pIn = document.createElement('input'); pIn.placeholder = 'PIN 6 digit'; pIn.value = rem.client_pin || '';
      pIn.style.cssText = 'margin-top:6px;background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12px;';
      const conBtn = document.createElement('button'); conBtn.className = 'primary'; conBtn.style.marginTop = '6px'; conBtn.textContent = 'Hubungkan & Matikan Qwen Lokal';
      conBtn.onclick = async () => {
        const url = uIn.value.trim(); const pin = pIn.value.trim();
        if (!url || !pin) { alert('Isi alamat server dan PIN.'); return; }
        conBtn.disabled = true; conBtn.textContent = 'Menghubungkan...';
        const r2 = await fetch('/api/network/connect', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,pin,use_tailscale:true})});
        const d2 = await r2.json();
        if (!d2.ok) { alert(d2.error || 'Gagal terhubung'); conBtn.disabled = false; conBtn.textContent = 'Hubungkan & Matikan Qwen Lokal'; return; }
        await refreshStatus(); currentSession = null; await loadSessions(); switchTab('network', btn);
      };
      cliCard.appendChild(uIn); cliCard.appendChild(pIn); cliCard.appendChild(conBtn);
    }
    body.appendChild(cliCard);
  }
  if (tab === 'persona') {
    const r = await fetch('/api/persona');
    const d = await r.json();
    const hdr = document.createElement('div');
    hdr.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px;';
    const badge = document.createElement('span');
    badge.className = 'mem-badge';
    badge.textContent = d.is_custom ? 'Custom' : 'Default';
    const lbl = document.createElement('span');
    lbl.style.cssText = 'font-size:12px;color:var(--muted);flex:1;';
    lbl.textContent = 'System Prompt Persona';
    hdr.appendChild(lbl);
    hdr.appendChild(badge);
    body.appendChild(hdr);

    const ta = document.createElement('textarea');
    ta.rows = 7;
    ta.style.cssText = 'width:100%;min-height:140px;max-height:260px;resize:vertical;font-size:12.5px;line-height:1.45;';
    ta.value = d.persona || '';
    body.appendChild(ta);

    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:6px;';
    const saveBtn = document.createElement('button');
    saveBtn.className = 'primary';
    saveBtn.style.flex = '1';
    saveBtn.textContent = 'Simpan';
    saveBtn.onclick = async () => {
      const txt = ta.value.trim();
      if (!txt) { alert('Persona tidak boleh kosong'); return; }
      const res = await fetch('/api/persona', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({persona: txt})
      });
      const out = await res.json();
      if (!out.ok) { alert(out.error || 'Gagal menyimpan persona'); return; }
      switchTab('persona', btn);
    };
    const resetBtn = document.createElement('button');
    resetBtn.textContent = 'Reset Default';
    resetBtn.onclick = async () => {
      if (!confirm('Kembalikan persona ke default SOLUS?')) return;
      await fetch('/api/persona', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({reset: true})
      });
      switchTab('persona', btn);
    };
    row.appendChild(saveBtn);
    row.appendChild(resetBtn);
    body.appendChild(row);

    const hint = document.createElement('div');
    hint.style.cssText = 'font-size:11px;color:var(--muted);line-height:1.45;';
    hint.textContent = 'Langsung berlaku di pesan berikutnya tanpa restart model. Pertahankan aturan "Anda" vs "Saya" agar pembacaan memori tetap akurat.';
    body.appendChild(hint);
  }
  if (tab === 'models') {
    const [r, sr] = await Promise.all([fetch('/api/models'), fetch('/api/settings')]);
    const d = await r.json();
    const sd = sr.ok ? await sr.json() : {threads: 2, threads_batch: 4, ctx_size: 4096, cpu_count: 8};
    const perfCard = document.createElement('div');
    perfCard.className = 'item-card';
    perfCard.style.cssText = 'flex-direction:column;align-items:stretch;gap:6px;';
    const pTitle = document.createElement('div');
    pTitle.style.cssText = 'font-size:11.5px;color:var(--gold-bright);font-weight:700;';
    pTitle.textContent = 'Performa CPU (llama-server)';
    perfCard.appendChild(pTitle);

    const mkNumRow = (labelText, val, min, max) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;';
      const lbl = document.createElement('span');
      lbl.style.color = 'var(--muted)';
      lbl.textContent = labelText;
      const inp = document.createElement('input');
      inp.type = 'number'; inp.min = min; inp.max = max; inp.value = val;
      inp.style.cssText = 'width:68px;padding:4px 6px;border-radius:6px;border:1px solid var(--border);background:#120f0b;color:var(--text);font-size:12px;text-align:center;';
      row.appendChild(lbl); row.appendChild(inp);
      return {row, inp};
    };
    const tDec = mkNumRow('Threads Decode (-t)', sd.threads, 1, 16);
    const tBat = mkNumRow('Threads Batch (-tb)', sd.threads_batch, 1, 16);
    const ctxRow = document.createElement('div');
    ctxRow.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;';
    const ctxLbl = document.createElement('span');
    ctxLbl.style.color = 'var(--muted)';
    ctxLbl.textContent = 'Context Size (-c)';
    const ctxSel = document.createElement('select');
    ctxSel.style.cssText = 'padding:4px 6px;border-radius:6px;border:1px solid var(--border);background:#120f0b;color:var(--text);font-size:12px;';
    [1024, 2048, 4096, 8192].forEach(sz => {
      const o = document.createElement('option');
      o.value = sz; o.textContent = sz;
      if (Number(sd.ctx_size) === sz) o.selected = true;
      ctxSel.appendChild(o);
    });
    ctxRow.appendChild(ctxLbl); ctxRow.appendChild(ctxSel);

    const pHint = document.createElement('div');
    pHint.style.cssText = 'font-size:10.5px;color:var(--muted);line-height:1.35;';
    pHint.textContent = 'HP big.LITTLE (mis. Helio G99): -t 2 & -tb 4 paling cepat. Total CPU: ' + (sd.cpu_count || '-');

    const pSave = document.createElement('button');
    pSave.className = 'primary';
    pSave.textContent = 'Simpan & Restart Model';
    pSave.onclick = async () => {
      pSave.disabled = true; pSave.textContent = 'Menyimpan...';
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          threads: Number(tDec.inp.value),
          threads_batch: Number(tBat.inp.value),
          ctx_size: Number(ctxSel.value),
          restart: true,
        })
      });
      const out = await res.json();
      if (!out.ok) {
        alert(out.error || 'Gagal menyimpan pengaturan');
      } else {
        alert('Pengaturan tersimpan (-t ' + out.threads + ', -tb ' + out.threads_batch + ', -c ' + out.ctx_size + ')' + (out.restarted ? ' & model direstart.' : '.'));
      }
      await refreshStatus();
      switchTab('models', btn);
    };
    perfCard.appendChild(tDec.row);
    perfCard.appendChild(tBat.row);
    perfCard.appendChild(ctxRow);
    perfCard.appendChild(pHint);
    perfCard.appendChild(pSave);
    body.appendChild(perfCard);
    const secL = document.createElement('div');
    secL.style.cssText = 'font-size:11px;color:#fbbf24;margin:4px 0 6px;font-weight:700;';
    secL.textContent = 'Model Lokal (' + d.models.length + ')';
    body.appendChild(secL);
    if (!d.models.length) {
      const em = document.createElement('div'); em.className = 'item-card';
      em.textContent = 'Belum ada file .gguf lokal.'; body.appendChild(em);
    }
    d.models.forEach(m => {
      const card = document.createElement('div'); card.className = 'item-card';
      const title = document.createElement('span'); title.className = 'item-title';
      title.textContent = `${m.name} (${m.size_gb} GB)` + (m.active ? ' • Aktif' : '');
      card.appendChild(title);
      if (!m.active) {
        const btnUse = document.createElement('button'); btnUse.textContent = 'Pakai';
        btnUse.onclick = async () => {
          btnUse.disabled = true; btnUse.textContent = 'Memuat...';
          const res = await fetch('/api/models/use', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({model: m.name})});
          const jr = await res.json();
          if (!jr.ok) alert(jr.error || 'Gagal mengganti model');
          refreshStatus(); switchTab('models', btn);
        };
        const btnDel = document.createElement('button'); btnDel.textContent = '🗑'; btnDel.title = 'Hapus model';
        btnDel.onclick = async () => {
          if (!confirm('Hapus file model ' + m.name + '?')) return;
          await fetch('/api/models/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({model: m.name})});
          switchTab('models', btn);
        };
        card.appendChild(btnUse); card.appendChild(btnDel);
      }
      body.appendChild(card);
    });
    const secC = document.createElement('div');
    secC.style.cssText = 'font-size:11px;color:#fbbf24;margin:10px 0 6px;font-weight:700;';
    secC.textContent = 'Katalog Model (Unduh)';
    body.appendChild(secC);
    const ps = d.pull_status || {};
    if (ps.status === 'downloading') {
      const prog = document.createElement('div'); prog.className = 'item-card';
      prog.style.cssText = 'font-size:11px;color:#fde68a;';
      prog.textContent = `Mengunduh ${ps.filename || ''}... ${ps.percent || 0}%`;
      body.appendChild(prog);
      setTimeout(() => { if (activeTab === 'models') switchTab('models', btn); }, 1500);
    } else if (ps.status === 'error' && ps.error) {
      const err = document.createElement('div'); err.className = 'item-card';
      err.style.cssText = 'font-size:11px;color:#fca5a5;';
      err.textContent = 'Unduh gagal: ' + ps.error;
      body.appendChild(err);
    }
    (d.catalog || []).forEach(c => {
      const card = document.createElement('div'); card.className = 'item-card';
      card.style.cssText = 'flex-direction:column;align-items:stretch;gap:4px;';
      const top = document.createElement('div'); top.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:6px;';
      const nm = document.createElement('span'); nm.className = 'item-title';
      nm.textContent = `${c.name} [${c.tier}]`;
      top.appendChild(nm);
      if (c.installed) {
        const bd = document.createElement('span'); bd.style.cssText = 'font-size:10px;color:#86efac;'; bd.textContent = 'Terpasang';
        top.appendChild(bd);
      } else {
        const bdl = document.createElement('button'); bdl.textContent = `Unduh (${c.size_gb} GB)`;
        bdl.disabled = ps.status === 'downloading';
        bdl.onclick = async () => {
          await fetch('/api/models/pull', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: c.id})});
          switchTab('models', btn);
        };
        top.appendChild(bdl);
      }
      const desc = document.createElement('div'); desc.style.cssText = 'font-size:11px;color:#a69885;';
      desc.textContent = `RAM ~${c.ram_gb} GB • ${c.description}`;
      card.appendChild(top); card.appendChild(desc); body.appendChild(card);
    });
  }
}

function onKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
}

let activeAbort = null;

async function send() {
  const btn = document.getElementById('sendBtn');
  if (activeAbort) {
    activeAbort.abort();
    return;
  }
  const inp = document.getElementById('input');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  appendMsg('user', text);
  const bodyEl = appendMsg('assistant', 'Berpikir...');

  activeAbort = new AbortController();
  btn.textContent = 'Stop';
  btn.style.background = '#dc2626';
  let full = '';
  try {
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({session_id: currentSession, message: text}),
      signal: activeAbort.signal
    });
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const payload = JSON.parse(line.slice(6));
        if (payload.delta) {
          full += payload.delta;
          bodyEl.innerHTML = renderMarkdown(full);
        }
        if (payload.error) {
          full += (full ? '\n\n' : '') + '**[Error]:** ' + payload.error;
          bodyEl.innerHTML = renderMarkdown(full);
        }
        if (payload.tps) {
          document.getElementById('tpsPill').textContent = payload.tps + ' tok/s';
        }
        if (payload.done) {
          await loadMessages();
        }
      }
    }
  } catch (err) {
    if (err && err.name === 'AbortError') {
      bodyEl.innerHTML = renderMarkdown((full || '') + '\n\n*(Dihentikan)*');
    }
  } finally {
    activeAbort = null;
    btn.textContent = 'Kirim';
    btn.style.background = '';
  }
}

refreshStatus();
loadSessions();
</script>
</body>
</html>
"""


def open_browser(url: str) -> None:
    """Open URL in Android browser (Termux) or desktop default browser."""
    import os

    termux_open = shutil.which("termux-open-url")
    if termux_open:
        res = subprocess.run(
            [termux_open, url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode == 0:
            return

    am_bin = shutil.which("am") or "/system/bin/am"
    if os.path.exists(am_bin):
        clean_env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
        res = subprocess.run(
            [am_bin, "start", "-a", "android.intent.action.VIEW", "-d", url],
            env=clean_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode == 0:
            return

    try:
        webbrowser.open(url)
    except Exception:
        pass



PIN_LOGIN_PAGE = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SOLUS Remote Access</title>
<style>
  body { margin:0; font-family:system-ui,sans-serif; background:#0d0c09; color:#f3ece1; display:flex; align-items:center; justify-content:center; height:100vh; }
  .card { background:#181510; border:1px solid #2e281d; border-radius:14px; padding:22px; width:min(340px,90vw); display:flex; flex-direction:column; gap:12px; }
  h3 { margin:0; color:#fbbf24; }
  input { background:#221d15; color:#f3ece1; border:1px solid #2e281d; border-radius:8px; padding:10px; font-size:15px; }
  button { background:#d97706; color:#120d05; border:none; border-radius:8px; padding:10px; font-weight:700; cursor:pointer; }
  .err { color:#f87171; font-size:12.5px; min-height:16px; }
</style></head>
<body><div class="card">
  <h3>CYHOEDDUSS-SOLUS</h3>
  <div style="font-size:13px;color:#a69885;">Masukkan PIN akses HP Server untuk melanjutkan.</div>
  <input id="pin" type="password" inputmode="numeric" placeholder="PIN 6 digit" autofocus>
  <button onclick="login()">Masuk</button>
  <div id="err" class="err"></div>
</div>
<script>
async function login() {
  const pin = document.getElementById('pin').value.trim();
  const r = await fetch('/api/remote/verify', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pin})});
  const d = await r.json();
  if (d.ok) { location.reload(); } else { document.getElementById('err').textContent = d.error || 'PIN salah'; }
}
document.getElementById('pin').addEventListener('keydown', e => { if (e.key === 'Enter') login(); });
</script></body></html>"""

class SolusWebApp:
    """Controller backing the offline HTTP/SSE Web UI."""

    def __init__(
        self,
        config: SolusConfig,
        store: MemoryStore,
        manager: LlamaServerManager,
        client: LocalLLMClient,
    ) -> None:
        self.config = config
        self.store = store
        self.manager = manager
        self.client = client
        active_name = manager.active_model.name if manager.active_model else config.default_model
        self.context_builder = ContextBuilder(
            store=store,
            window_turns=4,
            active_model_name=active_name,
            persona_provider=config.get_persona_prompt,
        )
        self.toolset = DailyToolset(store=store)
        self.shutdown_event = threading.Event()
        self.server_ref: ThreadingHTTPServer | None = None
        self.remote_cfg: dict[str, Any] = dict(config.load_remote_config())
        self.remote_http = make_remote_http_client(str(self.remote_cfg.get("client_url") or ""))
        self._pull_lock = threading.Lock()
        self._pull_state: dict[str, Any] = {
            "status": "idle",
            "model_id": None,
            "filename": None,
            "percent": 0,
            "error": None,
        }

    def get_pull_status(self) -> dict[str, Any]:
        with self._pull_lock:
            return dict(self._pull_state)

    def start_model_pull(self, model_id: str) -> tuple[bool, str]:
        item = find_catalog_model(model_id)
        if item is None:
            return False, "Model tidak ditemukan di katalog"
        with self._pull_lock:
            if self._pull_state["status"] == "downloading":
                return False, "Sedang ada unduhan model yang berjalan"
            self._pull_state = {
                "status": "downloading",
                "model_id": item.id,
                "filename": item.filename,
                "percent": 0,
                "error": None,
            }

        def _worker() -> None:
            def _cb(done: int, total: int) -> None:
                pct = int(done * 100 / total) if total > 0 else 0
                with self._pull_lock:
                    self._pull_state["percent"] = pct

            try:
                self.config.download_catalog_model(item, progress_cb=_cb)
                with self._pull_lock:
                    self._pull_state["status"] = "done"
                    self._pull_state["percent"] = 100
            except Exception as exc:
                with self._pull_lock:
                    self._pull_state["status"] = "error"
                    self._pull_state["error"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return True, f"Mengunduh {item.filename}" 

    def get_status(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "healthy": self.manager.is_healthy(),
            "active_model": self.manager.active_model.name if self.manager.active_model else None,
            "default_model": self.config.default_model,
            "ctx_size": self.config.ctx_size,
            "remote_mode": self.remote_cfg.get("mode", "local"),
            "client_url": self.remote_cfg.get("client_url", ""),
        }

    def request_shutdown(self) -> None:
        self.shutdown_event.set()
        if self.server_ref is not None:
            threading.Thread(target=self.server_ref.shutdown, daemon=True).start()


def _make_handler(app: SolusWebApp) -> type[BaseHTTPRequestHandler]:
    class SolusHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_raw(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length > 0 else b"{}"

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_raw()
            return json.loads(raw.decode("utf-8"))

        def _is_loopback(self) -> bool:
            return self.client_address[0] in {"127.0.0.1", "::1"}

        def _has_valid_remote_pin(self) -> bool:
            if self._is_loopback():
                return True
            if app.remote_cfg.get("mode") != "server":
                return False
            expected = str(app.remote_cfg.get("server_pin") or "")
            if not expected:
                return False
            hdr = self.headers.get("X-Solus-Pin", "").strip()
            if hdr == expected:
                return True
            cookie = self.headers.get("Cookie", "")
            for part in cookie.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "solus_pin" and v.strip() == expected:
                    return True
            return False

        def _proxy_remote(self, method: str, path: str, raw_body: bytes = b"") -> bool:
            if app.remote_cfg.get("mode") != "client":
                return False
            base = str(app.remote_cfg.get("client_url") or "").rstrip("/")
            if not base:
                return False
            if path in {"/", "/api/shutdown", "/api/remote/verify"} or path.startswith("/api/network/"):
                return False
            target = base + self.path
            headers = {
                "X-Solus-Pin": str(app.remote_cfg.get("client_pin") or ""),
                "Content-Type": "application/json",
            }
            try:
                if path == "/api/chat":
                    with app.remote_http.stream("POST", target, content=raw_body, headers=headers) as resp:
                        self.send_response(resp.status_code)
                        self.send_header("Content-Type", resp.headers.get("Content-Type", "text/event-stream; charset=utf-8"))
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        for chunk in resp.iter_bytes():
                            if chunk:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                    return True
                resp = app.remote_http.request(method, target, content=raw_body if method == "POST" else None, headers=headers)
                content = resp.content
                if path == "/api/status" and resp.status_code == 200:
                    try:
                        data = resp.json()
                        data["remote_mode"] = "client"
                        data["client_url"] = base
                        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
                    except Exception:
                        pass
                self.send_response(resp.status_code)
                self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json; charset=utf-8"))
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return True
            except (BrokenPipeError, ConnectionResetError):
                return True
            except Exception as exc:
                self._send_json({"error": f"Server remote tidak terjangkau: {exc}"}, status=HTTPStatus.BAD_GATEWAY)
                return True

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if not self._is_loopback():
                if app.remote_cfg.get("mode") != "server":
                    self._send_json({"error": "Akses remote dinonaktifkan"}, status=HTTPStatus.FORBIDDEN)
                    return
                if not self._has_valid_remote_pin():
                    if path == "/":
                        raw = PIN_LOGIN_PAGE.encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    self._send_json({"error": "PIN remote diperlukan"}, status=HTTPStatus.UNAUTHORIZED)
                    return

            if path == "/api/network/status":
                if not self._is_loopback():
                    self._send_json({"error": "Hanya tersedia secara lokal"}, status=HTTPStatus.FORBIDDEN)
                    return
                web_port = app.server_ref.server_address[1] if app.server_ref else 8765
                self._send_json({"remote": app.remote_cfg, "network": get_network_status(), "web_port": web_port})
                return

            if self._proxy_remote("GET", path):
                return

            if path == "/":
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/status":
                self._send_json(app.get_status())
                return

            if path == "/api/sessions":
                sessions = [asdict(s) for s in app.store.list_sessions()]
                self._send_json({"sessions": sessions})
                return

            if path == "/api/messages":
                from urllib.parse import parse_qs

                qs = parse_qs(parsed.query)
                sid = (qs.get("session_id") or [""])[0]
                rec = app.store.ensure_session(sid) if sid else None
                msgs = app.store.get_recent_messages(sid, limit=40) if sid else []
                self._send_json(
                    {
                        "messages": msgs,
                        "compass": rec.compass if rec else {},
                    }
                )
                return

            if path == "/api/daily":
                self._send_json(
                    {
                        "notes": [asdict(n) for n in app.store.list_notes(include_done=True)],
                        "reminders": [asdict(r) for r in app.store.list_reminders(include_done=True)],
                    }
                )
                return

            if path == "/api/memories":
                self._send_json({"memories": [asdict(m) for m in app.store.list_memories(limit=100)]})
                return

            if path == "/api/persona":
                self._send_json(
                    {
                        "persona": app.config.get_persona_prompt(),
                        "default": DEFAULT_PERSONA_PROMPT,
                        "is_custom": app.config.persona_path.is_file(),
                    }
                )
                return

            if path == "/api/settings":
                import os as _os
                rt = app.config.load_runtime_settings()
                self._send_json({**rt, "cpu_count": _os.cpu_count() or 4})
                return

            if path == "/api/models":
                active_name = app.manager.active_model.name if app.manager.active_model else None
                discovered = app.config.discover_models()
                installed = {m.name for m in discovered}
                models = [
                    {"name": m.name, "size_gb": m.size_gb, "active": m.name == active_name}
                    for m in discovered
                ]
                catalog = [
                    {
                        "id": c.id,
                        "name": c.name,
                        "filename": c.filename,
                        "size_gb": c.size_gb,
                        "ram_gb": c.ram_gb,
                        "tier": c.tier,
                        "description": c.description,
                        "installed": c.filename in installed,
                    }
                    for c in MODEL_CATALOG
                ]
                self._send_json({"models": models, "catalog": catalog, "pull_status": app.get_pull_status()})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path == "/api/remote/verify":
                if app.remote_cfg.get("mode") != "server" and not self._is_loopback():
                    self._send_json({"ok": False, "error": "Mode server tidak aktif"}, status=HTTPStatus.FORBIDDEN)
                    return
                body = self._read_json()
                pin = str(body.get("pin") or "").strip()
                expected = str(app.remote_cfg.get("server_pin") or "")
                if not expected or pin != expected:
                    self._send_json({"ok": False, "error": "PIN salah"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                raw = json.dumps({"ok": True, "active_model": app.get_status()["active_model"]}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", f"solus_pin={pin}; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if not self._has_valid_remote_pin():
                status = HTTPStatus.FORBIDDEN if app.remote_cfg.get("mode") != "server" else HTTPStatus.UNAUTHORIZED
                self._send_json({"error": "Akses ditolak"}, status=status)
                return

            if path.startswith("/api/network/"):
                if not self._is_loopback():
                    self._send_json({"error": "Hanya tersedia secara lokal"}, status=HTTPStatus.FORBIDDEN)
                    return
                body = self._read_json()
                if path == "/api/network/tailscale":
                    act = str(body.get("action") or "").lower()
                    ok, msg = tailscale_up() if act == "up" else tailscale_down()
                    self._send_json({"ok": ok, "message": msg})
                    return
                if path == "/api/network/server":
                    enable = bool(body.get("enable"))
                    if enable:
                        if body.get("use_tailscale"):
                            tailscale_up()
                        pin = str(app.remote_cfg.get("server_pin") or "") or generate_pin()
                        app.remote_cfg["mode"] = "server"
                        app.remote_cfg["server_pin"] = pin
                    else:
                        app.remote_cfg["mode"] = "local"
                    app.config.save_remote_config(app.remote_cfg)
                    self._send_json({"ok": True, "remote": app.remote_cfg})
                    return
                if path == "/api/network/connect":
                    url = str(body.get("url") or "").strip().rstrip("/")
                    pin = str(body.get("pin") or "").strip()
                    if not url or not pin:
                        self._send_json({"ok": False, "error": "Alamat server dan PIN wajib diisi"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    if not url.startswith(("http://", "https://")):
                        url = "http://" + url
                    if body.get("use_tailscale"):
                        tailscale_up()
                    app.remote_http.close()
                    app.remote_http = make_remote_http_client(url)
                    try:
                        vr = app.remote_http.post(f"{url}/api/remote/verify", json={"pin": pin}, timeout=8.0)
                        vd = vr.json()
                        if vr.status_code != 200 or not vd.get("ok"):
                            self._send_json({"ok": False, "error": vd.get("error", "PIN ditolak")}, status=HTTPStatus.UNAUTHORIZED)
                            return
                    except Exception as exc:
                        self._send_json({"ok": False, "error": f"Tidak bisa terhubung ke {url}: {exc}"}, status=HTTPStatus.BAD_GATEWAY)
                        return
                    app.remote_cfg["mode"] = "client"
                    app.remote_cfg["client_url"] = url
                    app.remote_cfg["client_pin"] = pin
                    app.config.save_remote_config(app.remote_cfg)
                    app.manager.stop()
                    self._send_json({"ok": True, "remote": app.remote_cfg})
                    return
                if path == "/api/network/disconnect":
                    app.remote_cfg["mode"] = "local"
                    app.config.save_remote_config(app.remote_cfg)
                    if body.get("stop_tailscale"):
                        tailscale_down()
                    def _safe_start() -> None:
                        try:
                            app.manager.start()
                        except LlamaServerError:
                            pass
                    threading.Thread(target=_safe_start, daemon=True).start()
                    self._send_json({"ok": True, "remote": app.remote_cfg})
                    return

            if app.remote_cfg.get("mode") == "client" and path not in {"/api/shutdown"}:
                raw_body = self._read_raw()
                if self._proxy_remote("POST", path, raw_body=raw_body):
                    return

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "SOLUS shutting down"})
                app.request_shutdown()
                return

            if path == "/api/sessions":
                sid = uuid.uuid4().hex[:12]
                rec = app.store.ensure_session(sid)
                self._send_json(asdict(rec), status=HTTPStatus.CREATED)
                return

            if path == "/api/sessions/rename":
                body = self._read_json()
                app.store.rename_session(body.get("session_id", ""), body.get("title", ""))
                self._send_json({"ok": True})
                return

            if path == "/api/sessions/delete":
                body = self._read_json()
                self._send_json({"ok": app.store.delete_session(body.get("session_id", ""))})
                return

            if path == "/api/memories":
                body = self._read_json()
                c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Isi memori kosong"}, status=HTTPStatus.BAD_REQUEST); return
                cat = str(body.get("category") or "personal").strip().lower()
                key = str(body.get("key") or "").strip() or "_".join(c.lower().split()[:6])[:40]
                app.store.upsert_memory(key=key, content=c, category=cat, importance=2)
                self._send_json({"ok": True}); return
            if path == "/api/memories/update":
                body = self._read_json()
                try: mid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Isi memori kosong"}, status=HTTPStatus.BAD_REQUEST); return
                cat = str(body.get("category") or "").strip().lower() or None
                self._send_json({"ok": app.store.update_memory(mid, c, cat)}); return
            if path == "/api/memories/delete":
                body = self._read_json()
                try: mid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.delete_memory(mid)}); return
            if path == "/api/memories/dedup":
                removed = app.store.deduplicate_memories()
                self._send_json({"ok": True, "removed": removed}); return
            if path == "/api/daily/notes":
                body = self._read_json(); c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Catatan kosong"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": True, "id": app.store.add_note(c)}); return
            if path == "/api/daily/notes/done":
                body = self._read_json()
                try: nid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.mark_note_done(nid)}); return
            if path == "/api/daily/notes/update":
                body = self._read_json()
                try: nid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Catatan kosong"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.update_note(nid, c)}); return
            if path == "/api/daily/notes/delete":
                body = self._read_json()
                try: nid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.delete_note(nid)}); return
            if path == "/api/daily/reminders":
                body = self._read_json(); c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Pengingat kosong"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": True, "id": app.store.add_reminder(c, str(body.get("due_at") or "").strip())}); return
            if path == "/api/daily/reminders/done":
                body = self._read_json()
                try: rid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.mark_reminder_done(rid)}); return
            if path == "/api/daily/reminders/update":
                body = self._read_json()
                try: rid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                c = str(body.get("content") or "").strip()
                if not c: self._send_json({"error": "Pengingat kosong"}, status=HTTPStatus.BAD_REQUEST); return
                due = body.get("due_at")
                self._send_json({"ok": app.store.update_reminder(rid, c, str(due).strip() if due is not None else None)}); return
            if path == "/api/daily/reminders/delete":
                body = self._read_json()
                try: rid = int(body.get("id"))
                except (TypeError, ValueError): self._send_json({"error": "ID tidak valid"}, status=HTTPStatus.BAD_REQUEST); return
                self._send_json({"ok": app.store.delete_reminder(rid)}); return
            if path == "/api/persona":
                body = self._read_json()
                if body.get("reset"):
                    persona = app.config.reset_persona_prompt()
                else:
                    raw = str(body.get("persona") or "").strip()
                    if not raw:
                        self._send_json({"ok": False, "error": "Persona kosong"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    persona = app.config.set_persona_prompt(raw)
                self._send_json(
                    {
                        "ok": True,
                        "persona": persona,
                        "default": DEFAULT_PERSONA_PROMPT,
                        "is_custom": app.config.persona_path.is_file(),
                    }
                )
                return

            if path == "/api/settings":
                body = self._read_json()
                try:
                    t_val = int(body["threads"]) if "threads" in body else None
                    tb_val = int(body["threads_batch"]) if "threads_batch" in body else None
                    c_val = int(body["ctx_size"]) if "ctx_size" in body else None
                except (TypeError, ValueError):
                    self._send_json({"ok": False, "error": "Nilai harus berupa angka"}, status=HTTPStatus.BAD_REQUEST)
                    return
                saved = app.config.save_runtime_settings(
                    threads=t_val,
                    threads_batch=tb_val,
                    ctx_size=c_val,
                )
                restarted = False
                if body.get("restart") and app.manager.active_model is not None:
                    try:
                        active_name = app.manager.active_model.name
                        app.manager.restart(active_name)
                        restarted = True
                    except LlamaServerError as exc:
                        self._send_json(
                            {"ok": False, "error": f"Tersimpan, tapi gagal restart: {exc}", **saved},
                            status=HTTPStatus.BAD_REQUEST,
                        )
                        return
                self._send_json({"ok": True, **saved, "restarted": restarted})
                return

            if path == "/api/models/use":
                body = self._read_json()
                try:
                    active = app.manager.restart(body.get("model", ""))
                    app.config.set_preferred_model(active.name)
                    app.context_builder.active_model_name = active.name
                    self._send_json({"ok": True, "active_model": active.name})
                except LlamaServerError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/models/pull":
                body = self._read_json()
                ok, msg = app.start_model_pull(str(body.get("id") or ""))
                status = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
                self._send_json({"ok": ok, "message": msg}, status=status)
                return

            if path == "/api/models/delete":
                body = self._read_json()
                target = str(body.get("model") or "").strip()
                active_name = app.manager.active_model.name if app.manager.active_model else None
                if active_name and target == active_name:
                    self._send_json({"ok": False, "error": "Tidak bisa menghapus model yang sedang aktif"}, status=HTTPStatus.BAD_REQUEST)
                    return
                ok = app.config.delete_local_model(target)
                self._send_json({"ok": ok})
                return

            if path == "/api/chat":
                body = self._read_json()
                sid = body.get("session_id") or uuid.uuid4().hex[:12]
                user_text = str(body.get("message") or "").strip()
                if not user_text:
                    self._send_json({"error": "Pesan kosong"}, status=HTTPStatus.BAD_REQUEST)
                    return

                rec = app.store.ensure_session(sid)
                compass = SessionCompass.from_dict(rec.compass)
                needed_tools = detect_needed_tools(user_text)
                messages = app.context_builder.build_messages(
                    session_id=sid,
                    user_text=user_text,
                    compass=compass,
                )
                pre_execs = []
                if explicit_calc := extract_explicit_calc(user_text):
                    pre_execs.append(app.toolset.execute("quick_calc", explicit_calc))
                    needed_tools = [t for t in needed_tools if t != "quick_calc"]
                if explicit_fact := extract_explicit_memory_save(user_text):
                    pre_execs.append(app.toolset.execute("memory_recall", f"save: personal | {explicit_fact}"))
                    needed_tools = [t for t in needed_tools if t != "memory_recall"]
                if explicit_action := extract_explicit_daily_action(user_text):
                    pre_execs.append(app.toolset.execute(explicit_action[0], explicit_action[1]))
                if explicit_note := extract_explicit_note_add(user_text):
                    pre_execs.append(app.toolset.execute("note_list", f"add: {explicit_note}"))
                    needed_tools = [t for t in needed_tools if t != "note_list"]
                if explicit_rem := extract_explicit_reminder_add(user_text):
                    pre_execs.append(app.toolset.execute("reminder", f"add: {explicit_rem}"))
                    needed_tools = [t for t in needed_tools if t != "reminder"]
                elif is_reminder_list_query(user_text):
                    pre_execs.append(app.toolset.execute("reminder", "list"))
                    needed_tools = [t for t in needed_tools if t != "reminder"]
                if not explicit_note and is_note_list_query(user_text):
                    pre_execs.append(app.toolset.execute("note_list", "list"))
                    needed_tools = [t for t in needed_tools if t != "note_list"]
                for ex in pre_execs:
                    messages.insert(-1, {"role": "system", "content": f"[Info sistem: {ex.result}. Konfirmasikan dengan singkat tanpa format TOOL_CALL.]"})
                if needed_tools:
                    messages.insert(-1, {"role": "system", "content": app.toolset.build_tool_prompt(needed_tools)})

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()

                def emit(obj: dict[str, Any]) -> None:
                    self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                try:
                    reply_parts: list[str] = []
                    last_tps: float | None = None
                    for ex in pre_execs:
                        emit({"tool": asdict(ex)})

                    if needed_tools:
                        first = app.client.chat(messages, mode="precise")
                        parsed_call = parse_tool_call(first.content)
                        if parsed_call:
                            t_name, t_arg = parsed_call
                            exec_res = app.toolset.execute(t_name, t_arg)
                            emit({"tool": asdict(exec_res)})
                            messages.append({"role": "assistant", "content": first.content})
                            messages.append(
                                {
                                    "role": "system",
                                    "content": f"[Hasil Tool {exec_res.tool_name}]: {exec_res.result}\nSampaikan hasilnya secara natural ke pengguna.",
                                }
                            )
                        else:
                            reply_parts.append(first.content)
                            emit({"delta": first.content})
                            last_tps = first.tokens_per_second

                    if pre_execs and not needed_tools:
                        notices = "\n".join(f"✓ {ex.result}" for ex in pre_execs)
                        reply_parts.append(notices)
                        emit({"delta": notices})
                    else:
                        if not reply_parts:
                            for chunk in app.client.stream_chat(messages, mode="chat"):
                                if chunk.delta:
                                    reply_parts.append(chunk.delta)
                                    emit({"delta": chunk.delta})
                                if chunk.tokens_per_second is not None:
                                    last_tps = chunk.tokens_per_second
                                    emit({"tps": last_tps})
                        if pre_execs:
                            notices = "\n".join(f"✓ {ex.result}" for ex in pre_execs)
                            reply_parts.append("\n" + notices)
                            emit({"delta": "\n" + notices})
                    if not pre_execs:
                        auto_fact = extract_auto_memory_fact(user_text)
                        if auto_fact:
                            digest = hashlib.sha1(auto_fact.lower().encode("utf-8")).hexdigest()[:6]
                            app.store.upsert_memory(key=f"auto_{digest}", content=auto_fact, category="personal")
                            notice = f"\n\n✓ Memori tersimpan [personal]: {auto_fact}"
                            reply_parts.append(notice)
                            emit({"delta": notice})
                    assistant_text = "".join(reply_parts)
                    app.store.append_message(sid, "user", user_text)
                    app.store.append_message(sid, "assistant", assistant_text)
                    emit({"done": True, "tps": last_tps})

                    threading.Thread(
                        target=update_compass_and_memories,
                        kwargs={
                            "client": app.client,
                            "store": app.store,
                            "session_id": sid,
                            "compass": compass,
                            "user_text": user_text,
                            "assistant_text": assistant_text,
                            "allow_memory_extract": not bool(pre_execs),
                        },
                        daemon=True,
                    ).start()
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as exc:
                    try:
                        emit({"error": str(exc)})
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return SolusHandler


def create_web_server(
    app: SolusWebApp,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), _make_handler(app))
    app.server_ref = server
    return server


def run_web_server(
    app: SolusWebApp,
    host: str = "127.0.0.1",
    port: int = 8765,
    auto_open: bool = True,
) -> None:
    server = create_web_server(app, host=host, port=port)
    url = f"http://{host}:{port}"
    print(f"[SOLUS Web UI] Aktif di {url} (tekan Ctrl+C atau tombol Keluar di UI untuk mematikan)")
    if auto_open:
        threading.Timer(0.3, open_browser, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[SOLUS Web UI] Mematikan server...")
    finally:
        server.server_close()
