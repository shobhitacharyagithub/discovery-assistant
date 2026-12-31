// Discovery Assistant side panel. Talks only to the local server (Settings: URL + token).
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const view = $('#view');
const S = {
  settings: { server: 'http://localhost:8787', token: '' },
  config: null,
  call: null,
  tab: 'prep',
  cap: null,            // active capture {mode, tabId, ws, ctx, streams, audioEl, paused}
  interim: {},          // speaker -> interim text (audio mode)
  timers: [],
};
const CONSENT_SCRIPT = 'Before we start: I use an AI assistant that transcribes this call so I can take good notes. ' +
  'No audio is recorded. Is everyone OK with that?';
const ALL_PARTY = 'CA, CT, DE, FL, IL, MD, MA, MI, MT, NV, NH, OR, PA, WA';
const FALLBACK_MS = 20000;   // refresh anyway if new lines are waiting
const MIN_GAP_MS = 1500;     // at most one Claude update every 1.5 s
const TYPE_LABEL = { answer: 'Answer', follow_up: 'Follow up', handle_objection: 'Handle the objection', ask_next: 'Ask next' };

// ------------------------------------------------------------ helpers

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function md(text) {
  // Small Markdown subset: ## headings, - bullets, **bold**, [t](url), bare URLs.
  const inline = (s) => esc(s)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  let html = '', inList = false;
  for (const raw of String(text || '').split('\n')) {
    const line = raw.trimEnd();
    const li = line.match(/^\s*[-*]\s+(.*)/);
    if (li) { if (!inList) { html += '<ul>'; inList = true; } html += `<li>${inline(li[1])}</li>`; continue; }
    if (inList) { html += '</ul>'; inList = false; }
    const h = line.match(/^#{1,4}\s+(.*)/);
    if (h) html += `<h2>${inline(h[1])}</h2>`;
    else if (line.trim()) html += `<p>${inline(line)}</p>`;
  }
  return html + (inList ? '</ul>' : '');
}

function showError(msg) {
  const el = $('#error');
  el.textContent = msg || '';
  el.classList.toggle('hidden', !msg);
}

async function api(path, opts = {}) {
  const res = await fetch(S.settings.server.replace(/\/$/, '') + path, {
    method: opts.method || 'GET',
    headers: { 'X-DSC-Token': S.settings.token, ...(opts.body ? { 'Content-Type': 'application/json' } : {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* not JSON */ }
    throw new Error(`${res.status}: ${detail}`);
  }
  return opts.raw ? res : res.json();
}

async function guard(fn) {
  try { showError(''); return await fn(); } catch (e) { showError(e.message || String(e)); console.error(e); }
}

function setCall(call) {
  S.call = call;
  $('#callTitle').textContent = call ? call.company : '';
  $('#cost').textContent = call ? `$${call.cost.usd.toFixed(2)}` : '';
}

function clearTimers() { S.timers.forEach(clearInterval); S.timers = []; }

async function toMeet(tabId, msg) {
  try { return await chrome.tabs.sendMessage(tabId, msg); } catch (e) {
    throw new Error('Reload the Meet tab once (the extension was installed after it opened), then try again.');
  }
}

async function meetTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !/^https:\/\/meet\.google\.com\//.test(tab.url || '')) throw new Error('Open the Google Meet tab in this window first.');
  return tab;
}

// ------------------------------------------------------------ settings & home

async function loadSettings() {
  const s = await chrome.storage.local.get(['server', 'token', 'libraryId']);
  S.libraryId = s.libraryId || '';
  if (s.server) S.settings.server = s.server;
  if (s.token) S.settings.token = s.token;
}

function renderSettings() {
  clearTimers(); setCall(null);
  view.innerHTML = `
    <h2>Settings</h2>
    <p class="muted">Start the local server first (see README). Paste the LOCAL_TOKEN from server/.env here.</p>
    <label>Server URL</label><input id="sServer" type="text" value="${esc(S.settings.server)}">
    <label>Token</label><input id="sToken" type="password" value="${esc(S.settings.token)}">
    <div class="row"><button class="primary" data-act="saveSettings">Save and test</button>
      <button data-act="micPermission">Allow microphone…</button></div>
    <div id="sResult" class="card hidden"></div>`;
}

async function saveSettings() {
  S.settings.server = $('#sServer').value.trim() || 'http://localhost:8787';
  S.settings.token = $('#sToken').value.trim();
  await chrome.storage.local.set(S.settings);
  const c = await api('/config');
  S.config = c;
  const r = $('#sResult');
  r.classList.remove('hidden');
  r.innerHTML = `Connected.<br>Claude key: ${c.anthropic_configured ? 'set' : '<b>missing</b>'} ·
    Deepgram key: ${c.deepgram_configured ? 'set' : 'not set (captions or typed notes only)'}<br>
    Models: prep ${esc(c.models.prep)} (${esc(c.efforts.prep)}), live ${esc(c.models.live)} (${esc(c.efforts.live)}),
    wrap-up ${esc(c.models.after)} (${esc(c.efforts.after)})<br>Transcript retention: ${esc(c.transcript_retention)}
    <div class="row"><button class="primary" data-act="home">Start a call →</button></div>`;
}

async function renderHome() {
  clearTimers(); setCall(null);
  if (!S.settings.token) return renderSettings();
  S.config = await api('/config');
  const calls = await api('/calls');
  const libs = S.config.libraries || [];
  if (!libs.some((l) => l.id === S.libraryId)) S.libraryId = libs.length ? libs[0].id : '';
  const lib = libs.find((l) => l.id === S.libraryId);
  const custom = lib && lib.checklist.length;
  const box = (id, label, on) => `<label style="display:inline-block;margin-right:10px;color:inherit">
      <input type="checkbox" name="fw" value="${id}" ${on ? 'checked' : ''}> ${esc(label)}</label>`;
  const fw = (custom ? box(`lib:${lib.id}`, `Custom: ${lib.name}`, true) : '') +
    S.config.frameworks.map((f) => box(f.id, f.label, !lib && S.config.default_frameworks.includes(f.id))).join('');
  const libPicker = libs.length ? `<label>Library</label><select id="nLibrary">
      <option value="">None</option>${libs.map((l) => `<option value="${l.id}" ${l.id === S.libraryId ? 'selected' : ''}>${esc(l.name)} (${l.files.length} files)</option>`).join('')}
    </select>` : `<p class="muted">Tip: add your playbook and case studies under <a href="#" data-act="library">Library</a> and every call will use them.</p>`;
  view.innerHTML = `
    <h2>New discovery call</h2>
    <label>Prospect company *</label><input id="nCompany" type="text">
    <label>Website</label><input id="nWebsite" type="text" placeholder="example.com">
    <label>Attendees on their side (one per line: Name, Title)</label>
    <textarea id="nAttendees" placeholder="Dana Whitfield, VP Sales Ops"></textarea>
    <div class="row"><button class="small" data-act="readParticipants">Read names from Meet</button></div>
    <label>Your notes before the call</label><textarea id="nNotes"></textarea>
    ${libPicker}
    <label>Checklist</label><div>${fw}</div>${lib ? '<p class="muted">Leave all unticked to use only your library.</p>' : ''}
    <div class="row"><button class="primary" data-act="createCall">Create</button></div>
    <h3>Recent calls</h3>
    ${calls.length ? calls.map((c) => `<div class="callitem" data-act="open" data-id="${c.id}">
        <span>${esc(c.company)}</span><span class="muted">${esc(c.status)} · $${c.cost_usd.toFixed(2)} ·
        ${new Date(c.created * 1000).toLocaleDateString()}</span></div>`).join('') : '<p class="muted">None yet.</p>'}`;
}

async function readParticipants() {
  const tab = await meetTab();
  const r = await toMeet(tab.id, { type: 'participants' });
  if (!r || !r.names.length) throw new Error('No names found. Open the People panel in Meet, or type them.');
  const box = $('#nAttendees');
  box.value = (box.value ? box.value + '\n' : '') + r.names.join('\n');
}

async function createCall() {
  const company = $('#nCompany').value.trim();
  if (!company) throw new Error('Company is required.');
  const attendees = $('#nAttendees').value.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
    const [name, ...rest] = l.split(',');
    return { name: name.trim(), title: rest.join(',').trim() };
  });
  const frameworks = Array.from(document.querySelectorAll('input[name=fw]:checked')).map((i) => i.value);
  const library_id = $('#nLibrary') ? $('#nLibrary').value : '';
  if (frameworks.some((f) => f.startsWith('lib:') && f !== `lib:${library_id}`)) throw new Error('The custom checklist needs its library selected above.');
  if (!frameworks.length && !library_id) throw new Error('Pick a checklist, or choose a library to use only your files.');
  S.libraryId = library_id;
  await chrome.storage.local.set({ libraryId: library_id });
  let meet_url = '';
  try { meet_url = (await meetTab()).url; } catch (_) { /* not on Meet yet */ }
  const call = await api('/calls', { method: 'POST', body: {
    company, website: $('#nWebsite').value.trim(), attendees, notes: $('#nNotes').value, frameworks, meet_url, library_id } });
  await openCall(call.id, 'prep');
}

// ------------------------------------------------------------ call view

async function openCall(id, tab) {
  clearTimers();
  setCall(await api(`/calls/${id}`));
  S.tab = tab || (S.call.after ? 'wrap' : S.call.consent ? 'live' : 'prep');
  renderCall();
}

function renderCall() {
  clearTimers();
  const t = (k, label) => `<button data-act="tab" data-tab="${k}" class="${S.tab === k ? 'on' : ''}">${label}</button>`;
  view.innerHTML = `<div class="tabs">${t('prep', 'Prep')}${t('live', 'Live')}${t('wrap', 'Wrap-up')}</div><div id="tabBody"></div>`;
  ({ prep: renderPrep, live: renderLive, wrap: renderWrap })[S.tab]();
}

// ---- prep

function renderPrep() {
  const p = S.call.prep;
  const body = $('#tabBody');
  const who = S.call.attendees.map((a) => esc(a.name) + (a.title ? ` (${esc(a.title)})` : '')).join(', ') || '—';
  body.innerHTML = `
    <div class="muted">Attendees: ${who}</div>
    <div class="row">
      <button class="primary" data-act="prep" ${p.status === 'running' ? 'disabled' : ''}>
        ${p.status === 'done' ? 'Redo brief' : 'Write prep brief'}</button>
      <span class="status">${p.status === 'running' ? 'Researching the company… (1–2 min)' : ''}</span>
    </div>
    ${p.error ? `<div class="error">${esc(p.error)}</div>` : ''}
    <div class="brief">${p.brief ? md(p.brief) : '<p class="muted">The brief uses web search on the company and your notes. You can skip it.</p>'}</div>
    <div class="row"><button data-act="tab" data-tab="live">Go to the call →</button></div>`;
  if (p.status === 'running') {
    S.timers.push(setInterval(() => guard(async () => {
      const c = await api(`/calls/${S.call.id}`);
      setCall(c);
      if (c.prep.status !== 'running') renderCall();
    }), 4000));
  }
}

// ---- live

function renderLive() {
  const body = $('#tabBody');
  const c = S.call;
  if (!c.consent) {
    body.innerHTML = `
      <div class="card">
        <b>Consent first.</b> Read this out (or paste it in the Meet chat) before you start:
        <p><i id="script">${esc(CONSENT_SCRIPT)}</i></p>
        <button class="small" data-act="copyScript">Copy</button>
        <p class="muted">If anyone may be in an all-party consent state (${ALL_PARTY}) or you don't know where they are,
        everyone must agree. Outside the US (e.g. EU/UK) tell them why and how the transcript is used. This is not legal advice.</p>
        <label>How did they agree?</label>
        <select id="cHow"><option value="verbal">Said yes on the call</option><option value="chat">Agreed in the Meet chat</option>
          <option value="invite">Notice in the invite, nobody objected</option></select>
        <div class="row">
          <button class="primary" data-act="consent" data-yes="1">Everyone agreed</button>
          <button data-act="consent" data-yes="0">Someone declined (typed notes only)</button>
        </div>
      </div>`;
    return;
  }
  const allowed = c.consent.given;
  const dg = S.config && S.config.deepgram_configured;
  const capturing = !!S.cap;
  body.innerHTML = `
    <div class="row">
      ${allowed ? `
        <select id="mode" ${capturing ? 'disabled' : ''}>
          <option value="audio" ${dg ? '' : 'disabled'}>Live audio (Deepgram)</option>
          <option value="captions" ${dg ? '' : 'selected'}>Meet captions</option>
        </select>
        ${capturing ? `<span><span class="live-dot"></span>${S.cap.paused ? 'Paused' : 'Listening'}</span>
          <button class="small" data-act="pause">${S.cap.paused ? 'Resume' : 'Pause'}</button>
          <button class="small danger" data-act="stop">Stop</button>`
        : `<button class="primary small" data-act="start">Start listening</button>`}`
      : '<span class="muted">Consent declined: typed notes only.</span>'}
      <button class="small" data-act="suggest" title="Ask for a suggestion now">Refresh</button>
    </div>
    <div id="liveErr"></div>
    <div id="now"></div>
    <div id="tps"></div>
    <div class="row"><input id="note" type="text" placeholder="Type a note and press Enter (e.g. 'budget approved, ~150k')"></div>
    <details><summary><h3 style="display:inline">Transcript</h3></summary><div class="transcript" id="transcript"></div></details>
    <details><summary><h3 style="display:inline">Checklist <span id="coverage" class="muted"></span></h3></summary><div id="checklist"></div></details>
    <details><summary><h3 style="display:inline">Captured <span id="fcount" class="muted"></span></h3></summary><div id="findings"></div></details>
    <div class="row"><button data-act="tab" data-tab="wrap">End call and wrap up →</button></div>`;
  updateLive();
  updateTranscript();
  S.timers.push(setInterval(() => guard(autoSuggest), FALLBACK_MS));
}

function updateLive() {
  const c = S.call;
  setCall(c);
  if (!$('#now')) return;
  $('#liveErr').innerHTML = c.live.error ? `<div class="error">${esc(c.live.error)}</div>` : '';
  const n = c.live.now;
  const ago = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? `${s}s ago` : `${Math.round(s / 60)}m ago`; };
  let html = '';
  const writing = S.streaming && S.streaming.say && S.streaming.type !== 'none';
  if (writing) {   // suggestion being written right now
    const p = S.streaming;
    html += `<div class="nowcard ${p.type}"><div class="nowtype">${esc(TYPE_LABEL[p.type] || '…')}<span class="muted"> · now</span></div>
      <div class="moment">${esc(p.moment)}</div><div class="say">${esc(p.say)}<span class="caret">▍</span></div></div>`;
  }
  const hist = (c.live.history && c.live.history.length) ? c.live.history : (n && n.say ? [n] : []);
  hist.forEach((h, i) => {
    const latest = i === 0 && !writing;
    html += `<div class="nowcard ${h.type} ${latest ? '' : 'old'}" title="Click to copy">
      <div class="nowtype">${esc(TYPE_LABEL[h.type] || '')}<span class="muted"> · ${ago(h.at)}</span></div>
      ${latest ? `<div class="moment">${esc(h.moment)}</div>` : ''}
      <div class="say">${esc(h.say)}</div>
      ${latest && h.why ? `<div class="why">${esc(h.why)}</div>` : ''}</div>`;
  });
  $('#now').innerHTML = html || '<p class="muted">Suggestions follow the conversation: they appear a moment after someone speaks, and earlier ones stay below.</p>';
  const tps = c.live.talking_points || [];
  $('#tps').innerHTML = tps.length ? `<h3>From your library</h3>` + tps.map((t) =>
    `<div class="tp">${esc(t.point)} <span class="muted">(${esc(t.source)})</span></div>`).join('') : '';
  const items = c.checklist_items;
  let covered = 0;
  $('#checklist').innerHTML = items.map((it) => {
    const st = c.live.checklist[it.id] || { status: 'not_covered', evidence: '' };
    if (st.status === 'covered') covered++;
    return `<div class="chk"><span class="pill ${st.status}" data-act="cycle" data-id="${it.id}"
      title="Click to change">${st.status.replace('_', ' ')}</span>
      <div class="lbl">${esc(it.label)} <span class="tag">${esc(it.framework)}</span>
      ${st.evidence ? `<div class="ev">“${esc(st.evidence)}”</div>` : ''}</div></div>`;
  }).join('');
  $('#coverage').textContent = `${covered}/${items.length} covered`;
  const fs = c.findings.slice().reverse();
  $('#fcount').textContent = fs.length ? `${fs.length}` : '';
  $('#findings').innerHTML = fs.length ? fs.map((f) => `<div class="finding ${f.status}">
      <span class="tag">${esc(f.type.replace('_', ' '))}</span><span class="t">${esc(f.text)}</span>
      <button class="small" data-act="finding" data-id="${f.id}" data-st="confirmed" title="Correct">✓</button>
      <button class="small" data-act="finding" data-id="${f.id}" data-st="rejected" title="Wrong">✗</button></div>`).join('')
    : '<p class="muted">Pains, budget, dates and people appear here as they come up.</p>';
}

function updateTranscript() {
  const el = $('#transcript');
  if (!el) return;
  const segs = S.call.segments.slice(-60);
  const cls = (sp) => (sp === 'You' ? 'you' : sp === 'Note' ? '' : 'them');
  let html = segs.map((s) => `<div><span class="${cls(s.speaker)}">${esc(s.speaker)}:</span> ${esc(s.text)}</div>`).join('');
  for (const [sp, text] of Object.entries(S.interim)) {
    if (text) html += `<div class="interim"><span class="${cls(sp)}">${esc(sp)}:</span> ${esc(text)}</div>`;
  }
  el.innerHTML = html || '<span class="muted">Nothing yet.</span>';
  el.scrollTop = el.scrollHeight;
}

let lastSuggestAt = 0, suggestTimer = null, inflight = false;

async function suggest(force) {
  if (inflight) return;
  inflight = true;
  lastSuggestAt = Date.now();
  try {
    const c = await streamSuggest(force);
    if (!c) return;
    const local = S.call.segments;   // keep lines that arrived while Claude was writing
    S.call = c;
    if (local.length > c.segments.length) S.call.segments = local;
    updateLive();
  } finally {
    inflight = false;
    if (S.streaming) { S.streaming = null; updateLive(); }
  }
}

// Reads the server-sent events: shows the suggestion word by word, returns the updated call at the end.
async function streamSuggest(force) {
  const res = await api(`/calls/${S.call.id}/suggest/stream${force ? '?force=true' : ''}`, { method: 'POST', raw: true });
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '', done = null;
  for (;;) {
    const { value, done: end } = await reader.read();
    if (end) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = (block.match(/^event: (.*)$/m) || [])[1];
      const data = JSON.parse((block.match(/^data: (.*)$/m) || [, '{}'])[1]);
      if (ev === 'partial') {
        const was = S.streaming && S.streaming.say;
        S.streaming = data;
        if (data.say || was) updateLive();   // nothing to redraw until answer text arrives
      }
      else if (ev === 'done') done = data;
    }
  }
  S.streaming = null;
  return done;
}

async function autoSuggest() {
  if (S.tab !== 'live' || !S.call) return;
  if (S.call.segments.length > S.call.sent_segments) await suggest(false);
}

// Refresh soon after someone finishes speaking: 0.3 s after a prospect line, 1.5 s after yours (so their reply can land).
function scheduleSuggest(speaker) {
  if (S.tab !== 'live' || !S.call) return;
  clearTimeout(suggestTimer);
  const quiet = speaker === 'You' || speaker === 'Note' ? 1500 : 300;
  const wait = Math.max(quiet, MIN_GAP_MS - (Date.now() - lastSuggestAt));
  suggestTimer = setTimeout(() => guard(async () => {
    if (inflight) { scheduleSuggest(speaker); return; }
    await autoSuggest();
  }), wait);
}

async function addNote() {
  const box = $('#note');
  const text = box.value.trim();
  if (!text) return;
  box.value = '';
  await api(`/calls/${S.call.id}/segments`, { method: 'POST', body: { source: 'notes', segments: [{ speaker: 'Note', text }] } });
  S.call.segments.push({ speaker: 'Note', text });
  updateTranscript();
  scheduleSuggest('Note');
}

// ---- capture

async function startCapture() {
  const mode = $('#mode').value;
  const tab = await meetTab();
  if (mode === 'captions') {
    const r = await toMeet(tab.id, { type: 'captions-start' });
    S.cap = { mode, tabId: tab.id, paused: false };
    if (!r.found) showError('Turn on captions (CC) in Meet; lines will appear here once they do.');
  } else {
    await startAudio(tab);
  }
  renderLive();
}

async function startAudio(tab) {
  let mic;
  try {
    mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (e) {
    chrome.tabs.create({ url: chrome.runtime.getURL('permission.html') });
    throw new Error('Allow the microphone in the tab that just opened, then press Start again.');
  }
  let streamId;
  try {
    streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tab.id });
  } catch (e) {
    mic.getTracks().forEach((t) => t.stop());
    throw new Error('Chrome would not share the Meet tab audio. Click the Discovery Assistant icon while on the Meet tab, then press Start. (' + e.message + ')');
  }
  const tabStream = await navigator.mediaDevices.getUserMedia({
    audio: { mandatory: { chromeMediaSource: 'tab', chromeMediaSourceId: streamId } }, video: false });
  // Capturing a tab mutes it; play it back so you still hear the call.
  const audioEl = new Audio();
  audioEl.srcObject = tabStream;
  await audioEl.play();

  const ctx = new AudioContext({ sampleRate: 16000 });
  await ctx.audioWorklet.addModule('pcm-worklet.js');
  const merger = ctx.createChannelMerger(2);
  const mono = () => { const g = ctx.createGain(); g.channelCount = 1; g.channelCountMode = 'explicit'; g.channelInterpretation = 'speakers'; return g; };
  const m = mono(), t = mono();
  ctx.createMediaStreamSource(mic).connect(m).connect(merger, 0, 0);       // channel 0 = You
  ctx.createMediaStreamSource(tabStream).connect(t).connect(merger, 0, 1); // channel 1 = Them
  const node = new AudioWorkletNode(ctx, 'pcm-writer', { numberOfInputs: 1, numberOfOutputs: 1,
    channelCount: 2, channelCountMode: 'explicit', outputChannelCount: [2] });
  const silent = ctx.createGain(); silent.gain.value = 0;
  merger.connect(node).connect(silent).connect(ctx.destination);

  const wsUrl = S.settings.server.replace(/^http/, 'ws').replace(/\/$/, '') +
    `/calls/${S.call.id}/audio?token=${encodeURIComponent(S.settings.token)}`;
  const ws = new WebSocket(wsUrl);
  ws.binaryType = 'arraybuffer';
  const cap = { mode: 'audio', tabId: tab.id, ws, ctx, streams: [mic, tabStream], audioEl, paused: false };
  node.port.onmessage = (e) => { if (!cap.paused && ws.readyState === WebSocket.OPEN) ws.send(e.data); };
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'transcript') {
      if (msg.final) { S.interim[msg.speaker] = ''; S.call.segments.push({ speaker: msg.speaker, text: msg.text }); scheduleSuggest(msg.speaker); }
      else S.interim[msg.speaker] = msg.text;
      updateTranscript();
    } else if (msg.type === 'error') showError(msg.message);
  };
  ws.onclose = (e) => {
    if (S.cap === cap) { stopCapture(true); if (e.code >= 4000) showError(`Audio connection closed (${e.code} ${e.reason || ''}).`); }
  };
  S.cap = cap;
}

async function stopCapture(silentStop) {
  const cap = S.cap;
  if (!cap) return;
  S.cap = null;
  if (cap.mode === 'captions') {
    try { await chrome.tabs.sendMessage(cap.tabId, { type: 'captions-stop' }); } catch (_) { /* tab gone */ }
  } else {
    try { if (cap.ws.readyState === WebSocket.OPEN) cap.ws.send(JSON.stringify({ type: 'stop' })); } catch (_) { /* closed */ }
    setTimeout(() => { try { cap.ws.close(); } catch (_) { /* closed */ } }, 3000);
    cap.streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
    cap.audioEl.pause();
    cap.ctx.close();
  }
  S.interim = {};
  if (!silentStop && S.tab === 'live') renderLive();
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (msg.type !== 'caption' || !S.cap || S.cap.mode !== 'captions' || S.cap.paused) return;
  if (!S.call || sender.tab?.id !== S.cap.tabId) return;
  const seg = { speaker: msg.speaker, text: msg.text };
  S.call.segments.push(seg);
  updateTranscript();
  guard(async () => {
    await api(`/calls/${S.call.id}/segments`, { method: 'POST', body: { source: 'captions', segments: [seg] } });
    scheduleSuggest(seg.speaker);
  });
});

// ---- wrap-up

function renderWrap() {
  const body = $('#tabBody');
  const a = S.call.after;
  if (!a) {
    body.innerHTML = `
      <p>Ending the call stops listening and writes the summary, deal sheet, follow-up email and next steps.</p>
      ${S.config && S.config.transcript_retention !== 'keep' ? '<p class="muted">The transcript is deleted once the wrap-up is saved (setting: summary only).</p>' : ''}
      <div class="row"><button class="primary" data-act="finish">End call and write wrap-up</button><span class="status" id="finStatus"></span></div>`;
    return;
  }
  const labels = Object.fromEntries((S.config?.deal_fields || []).map((f) => [f.key, f.label]));
  const rows = Object.keys(labels).map((k) => {
    const r = a.deal_sheet[k] || { value: '', quote: '', confidence: 'low', status: 'empty' };
    if (r.status === 'rejected') return `<tr><td class="f">${esc(labels[k])}</td><td class="muted">rejected
      <button class="small link" data-act="deal" data-f="${k}" data-st="suggested">undo</button></td></tr>`;
    return `<tr><td class="f">${esc(labels[k])}</td><td>
      ${r.value ? `<span class="${r.confidence === 'low' ? 'conf-low' : ''}">${esc(r.value)}</span>` : '<span class="muted">—</span>'}
      ${r.status === 'accepted' ? ' ✓' : ''}
      ${r.quote ? `<div class="quote">“${esc(r.quote)}”</div>` : ''}
      <div class="row">
        ${r.value && r.status !== 'accepted' ? `<button class="small" data-act="deal" data-f="${k}" data-st="accepted">✓</button>` : ''}
        ${r.value ? `<button class="small" data-act="deal" data-f="${k}" data-st="rejected">✗</button>` : ''}
        <button class="small" data-act="dealEdit" data-f="${k}">Edit</button></div></td></tr>`;
  }).join('');
  body.innerHTML = `
    <h3>Summary</h3><div class="brief">${md(a.summary)}</div>
    <p><b>Qualification ${a.qualification.score}/100.</b> ${esc(a.qualification.rationale)}</p>
    <h3>Deal sheet</h3><table>${rows}</table>
    <h3>Next steps</h3><ul>${a.next_steps.map((s) => `<li>${esc(s.action)} <span class="muted">(${esc(s.owner)}${s.due ? ', ' + esc(s.due) : ''})</span></li>`).join('')}</ul>
    <h3>Still unknown</h3><ul>${a.open_questions.map((q) => `<li>${esc(q)}</li>`).join('')}</ul>
    <h3>Follow-up email</h3>
    <div><b>${esc(a.email.subject)}</b></div><pre class="email">${esc(a.email.body)}</pre>
    <div class="row"><button class="small" data-act="copyEmail">Copy email</button></div>
    <h3>Export</h3>
    <div class="row"><button class="small" data-act="export" data-fmt="md">Markdown</button>
      <button class="small" data-act="export" data-fmt="csv">CSV (deal sheet)</button>
      <button class="small" data-act="export" data-fmt="json">JSON</button>
      ${S.call.status !== 'done' ? '<button class="small primary" data-act="done">Mark done</button>' : '<span class="muted">Done</span>'}</div>
    <p class="muted">Nothing is sent anywhere: copy the email into Gmail yourself, and paste the deal sheet into your CRM.</p>`;
}

async function finish() {
  await stopCapture(true);
  const btn = document.querySelector('[data-act=finish]');
  if (btn) btn.disabled = true;
  $('#finStatus').textContent = 'Writing the wrap-up… (20–60 s)';
  try {
    if (S.call.segments.length > S.call.sent_segments) await suggest(false).catch(() => {});
    setCall(await api(`/calls/${S.call.id}/finish`, { method: 'POST' }));
    renderCall();
  } finally {
    if (btn) btn.disabled = false;
    const st = $('#finStatus'); if (st) st.textContent = '';
  }
}

async function download(fmt) {
  const res = await api(`/calls/${S.call.id}/export?fmt=${fmt}`, { raw: true });
  const blob = await res.blob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `discovery-${S.call.company.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}.${fmt}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}


// ------------------------------------------------------------ library

let draftItems = null;   // checklist being edited

async function renderLibrary(libId) {
  clearTimers(); setCall(null);
  const libs = await api('/libraries');
  if (!libs.length) {
    view.innerHTML = `
      <h2>Library</h2>
      <p>Add your own documents once (playbook, service descriptions, case studies, references, pricing rules).
      Every call can use them: suggestions draw on them and show the source, and Claude can draft a custom checklist from them.</p>
      <label>Library name</label><input id="lName" type="text" value="My sales library">
      <div class="row"><button class="primary" data-act="libCreate">Create library</button></div>`;
    return;
  }
  const lib = libs.find((l) => l.id === (libId || S.libraryId)) || libs[0];
  S.libraryId = lib.id;
  await chrome.storage.local.set({ libraryId: lib.id });
  const pct = Math.round((lib.chars / lib.max_chars) * 100);
  if (!draftItems) draftItems = lib.checklist.length ? JSON.parse(JSON.stringify(lib.checklist)) : null;
  view.innerHTML = `
    <h2>${esc(lib.name)}</h2>
    ${libs.length > 1 ? `<select data-act-change="libSwitch">${libs.map((l) => `<option value="${l.id}" ${l.id === lib.id ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}</select>` : ''}
    <h3>Files <span class="muted">${lib.files.length} · ${pct}% of the space used</span></h3>
    ${lib.files.map((f) => `<div class="finding"><span class="t">${esc(f.name)}</span>
        <span class="muted">${f.pages ? f.pages + ' pages · ' : ''}${Math.round(f.chars / 1000)}k chars</span>
        <button class="small" data-act="libRemoveFile" data-id="${f.id}" title="Remove">✗</button></div>`).join('') || '<p class="muted">No files yet.</p>'}
    <div class="row"><input id="lFiles" type="file" multiple accept=".pdf,.docx,.txt,.md">
      <span class="status" id="lStatus"></span></div>
    <p class="muted">PDF, Word (.docx), .txt or .md, up to 10 MB each and about 300 pages in total. Files stay on this Mac; their text is sent to Claude during calls.</p>
    <h3>Custom checklist</h3>
    <p class="muted">The topics your documents say to cover. Claude drafts them; you edit and save once. Then tick "Custom: ${esc(lib.name)}" when you create a call.</p>
    <div class="row"><button data-act="libDraft" ${lib.files.length ? '' : 'disabled'}>${draftItems ? 'Redraft from files' : 'Draft from files'}</button>
      <span class="status" id="dStatus"></span></div>
    <div id="draft"></div>
    <div class="row"><button class="link" data-act="libNew">+ another library</button>
      <button class="link danger" data-act="libDelete">Delete this library</button></div>`;
  renderDraft();
}

function renderDraft() {
  const el = $('#draft');
  if (!el) return;
  if (!draftItems) { el.innerHTML = ''; return; }
  el.innerHTML = draftItems.map((it, i) => `<div class="card">
      <div class="row"><input type="text" data-di="${i}" data-f="label" value="${esc(it.label)}" placeholder="Topic">
        <button class="small" data-act="draftRemove" data-i="${i}" title="Remove">✗</button></div>
      <input type="text" data-di="${i}" data-f="description" value="${esc(it.description)}" placeholder="What a good answer tells you">
      <textarea data-di="${i}" data-f="sample_questions" placeholder="Sample questions, one per line">${esc((it.sample_questions || []).filter(Boolean).join('\n'))}</textarea>
    </div>`).join('') + `<div class="row"><button class="small" data-act="draftAdd">+ Add topic</button>
      <button class="primary" data-act="draftSave">Save checklist</button></div>`;
}

function readDraftInputs() {
  document.querySelectorAll('[data-di]').forEach((inp) => {
    const it = draftItems[+inp.dataset.di];
    if (!it) return;
    it[inp.dataset.f] = inp.dataset.f === 'sample_questions' ? inp.value.split('\n').map((q) => q.trim()).filter(Boolean) : inp.value;
  });
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',')[1] || '');
    r.onerror = () => reject(new Error(`Could not read ${file.name}`));
    r.readAsDataURL(file);
  });
}

async function uploadFiles(input) {
  const files = Array.from(input.files || []);
  const errors = [];
  for (const [i, f] of files.entries()) {
    $('#lStatus').textContent = `Reading ${f.name} (${i + 1}/${files.length})…`;
    try {
      await api(`/libraries/${S.libraryId}/files`, { method: 'POST', body: { filename: f.name, data_base64: await fileToBase64(f) } });
    } catch (e) { errors.push(e.message); }
  }
  await renderLibrary(S.libraryId);
  if (errors.length) showError(errors.join(' · '));
}

// ------------------------------------------------------------ events

const NEXT = { not_covered: 'partial', partial: 'covered', covered: 'not_covered' };

view.addEventListener('click', (e) => {
  const card = e.target.closest('.nowcard');
  if (card) {
    navigator.clipboard.writeText(card.querySelector('.say').textContent.trim());
    return;
  }
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  guard(async () => {
    switch (act) {
      case 'saveSettings': return saveSettings();
      case 'home': return renderHome();
      case 'library': e.preventDefault(); draftItems = null; return renderLibrary();
      case 'libCreate': {
        const lib = await api('/libraries', { method: 'POST', body: { name: $('#lName').value } });
        draftItems = null; return renderLibrary(lib.id);
      }
      case 'libNew': {
        const name = prompt('Name of the new library');
        if (!name) return;
        const lib = await api('/libraries', { method: 'POST', body: { name } });
        draftItems = null; return renderLibrary(lib.id);
      }
      case 'libDelete':
        if (!confirm('Delete this library and its files from this Mac? Past calls keep their notes.')) return;
        await api(`/libraries/${S.libraryId}`, { method: 'DELETE' });
        S.libraryId = ''; draftItems = null; return renderLibrary();
      case 'libRemoveFile':
        await api(`/libraries/${S.libraryId}/files/${el.dataset.id}`, { method: 'DELETE' });
        return renderLibrary(S.libraryId);
      case 'libDraft': {
        el.disabled = true; $('#dStatus').textContent = 'Claude is reading your files… (20–60 s)';
        try {
          const r = await api(`/libraries/${S.libraryId}/draft-checklist`, { method: 'POST' });
          draftItems = r.items;
          $('#dStatus').textContent = `Drafted ${r.items.length} topics ($${r.cost.usd.toFixed(3)}). Edit, then Save.`;
          renderDraft();
        } finally { el.disabled = false; }
        return;
      }
      case 'draftAdd': readDraftInputs(); draftItems.push({ key: '', label: '', description: '', sample_questions: [] }); return renderDraft();
      case 'draftRemove': readDraftInputs(); draftItems.splice(+el.dataset.i, 1); return renderDraft();
      case 'draftSave': {
        readDraftInputs();
        const lib = await api(`/libraries/${S.libraryId}/checklist`, { method: 'PUT', body: { items: draftItems.filter((i) => i.label.trim()) } });
        draftItems = JSON.parse(JSON.stringify(lib.checklist));
        renderDraft();
        $('#dStatus').textContent = `Saved ${lib.checklist.length} topics.`;
        return;
      }
      case 'micPermission': return chrome.tabs.create({ url: chrome.runtime.getURL('permission.html') });
      case 'readParticipants': return readParticipants();
      case 'createCall': return createCall();
      case 'open': return openCall(el.dataset.id);
      case 'tab': S.tab = el.dataset.tab; return renderCall();
      case 'prep': setCall(await api(`/calls/${S.call.id}/prep`, { method: 'POST' })); return renderCall();
      case 'copyScript': return navigator.clipboard.writeText(CONSENT_SCRIPT);
      case 'consent':
        setCall(await api(`/calls/${S.call.id}/consent`, { method: 'POST',
          body: { everyone_agreed: el.dataset.yes === '1', how: $('#cHow').value, all_party_rules: true } }));
        return renderLive();
      case 'start': return startCapture();
      case 'pause': S.cap.paused = !S.cap.paused; return renderLive();
      case 'stop': return stopCapture(false);
      case 'suggest': return suggest(true);
      case 'cycle': {
        const cur = (S.call.live.checklist[el.dataset.id] || { status: 'not_covered' }).status;
        S.call = await api(`/calls/${S.call.id}/checklist/${el.dataset.id}`, { method: 'PATCH', body: { status: NEXT[cur] } });
        return updateLive();
      }
      case 'finding':
        S.call = await api(`/calls/${S.call.id}/findings/${el.dataset.id}`, { method: 'PATCH', body: { status: el.dataset.st } });
        return updateLive();
      case 'finish': return finish();
      case 'deal':
        setCall(await api(`/calls/${S.call.id}/deal/${el.dataset.f}`, { method: 'PATCH', body: { status: el.dataset.st } }));
        return renderWrap();
      case 'dealEdit': {
        const cur = (S.call.after.deal_sheet[el.dataset.f] || {}).value || '';
        const v = prompt('Value', cur);
        if (v === null) return;
        setCall(await api(`/calls/${S.call.id}/deal/${el.dataset.f}`, { method: 'PATCH', body: { value: v } }));
        return renderWrap();
      }
      case 'copyEmail': return navigator.clipboard.writeText(`Subject: ${S.call.after.email.subject}\n\n${S.call.after.email.body}`);
      case 'export': return download(el.dataset.fmt);
      case 'done': setCall(await api(`/calls/${S.call.id}/done`, { method: 'POST' })); return renderWrap();
    }
  });
});

view.addEventListener('change', (e) => {
  if (e.target.id === 'lFiles') guard(() => uploadFiles(e.target));
  else if (e.target.dataset.actChange === 'libSwitch') { draftItems = null; guard(() => renderLibrary(e.target.value)); }
  else if (e.target.id === 'nLibrary') { S.libraryId = e.target.value; chrome.storage.local.set({ libraryId: S.libraryId }).then(() => guard(renderHome)); }
});

view.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && e.target.id === 'note') guard(addNote);
});

$('#homeBtn').addEventListener('click', () => guard(async () => { await stopCapture(true); await renderHome(); }));
$('#libraryBtn').addEventListener('click', () => guard(async () => { await stopCapture(true); draftItems = null; await renderLibrary(); }));
$('#settingsBtn').addEventListener('click', () => guard(async () => { await stopCapture(true); renderSettings(); }));

(async () => {
  await loadSettings();
  guard(renderHome);
})();
