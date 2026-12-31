// Runs on meet.google.com. Two best-effort helpers (Meet's page changes often, so both may need updating):
//  1. Captions mode: read Meet's own live captions (turn on CC in Meet) and send finished lines to the side panel.
//  2. Participants: read names from the People panel / tiles so the seller doesn't have to type them.

let observer = null;
let pending = new Map();   // block element -> {speaker, text, changed}
let flushTimer = null;

function captionRegion() {
  return document.querySelector('[role="region"][aria-label*="aption" i]') ||
         document.querySelector('div[jsname="dsyhDe"]') ||
         document.querySelector('.a4cQT');
}

function readBlock(block) {
  // A caption block is usually: speaker avatar + name, then the words.
  const lines = (block.innerText || '').split('\n').map((s) => s.trim()).filter(Boolean);
  if (lines.length === 0) return null;
  if (lines.length === 1) return { speaker: 'Them', text: lines[0] };
  return { speaker: lines[0].slice(0, 60), text: lines.slice(1).join(' ') };
}

function scan() {
  const region = captionRegion();
  if (!region) return;
  const blocks = Array.from(region.children).filter((el) => (el.innerText || '').trim());
  const now = Date.now();
  for (const b of blocks) {
    const r = readBlock(b);
    if (!r) continue;
    const old = pending.get(b);
    if (!old || old.text !== r.text) pending.set(b, { ...r, changed: now, sent: old ? old.sent : '',
      first: old ? old.first : now, lastSent: old ? old.lastSent : 0 });
  }
}

function flush(force) {
  // Send the new words of a block once it has stopped changing for 2 s (or when the block disappears).
  const now = Date.now();
  const region = captionRegion();
  for (const [b, r] of pending) {
    const gone = !region || !region.contains(b);
    // send when the block has been still for 0.9 s, or every 6 s while someone talks for a long time
    if (force || gone || now - r.changed > 600 || (now - (r.lastSent || r.first || now) > 6000 && r.text !== r.sent)) {
      let text = r.text;
      if (r.sent && text.startsWith(r.sent)) text = text.slice(r.sent.length).trim();
      if (text) chrome.runtime.sendMessage({ type: 'caption', speaker: r.speaker, text }).catch(() => {});
      r.sent = r.text;
      r.lastSent = now;
      if (gone) pending.delete(b);
    }
  }
}

function startCaptions() {
  if (observer) return { ok: true, found: !!captionRegion() };
  observer = new MutationObserver(scan);
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  flushTimer = setInterval(() => flush(false), 250);
  return { ok: true, found: !!captionRegion() };
}

function stopCaptions() {
  if (observer) observer.disconnect();
  observer = null;
  clearInterval(flushTimer);
  flush(true);
  pending = new Map();
  return { ok: true };
}

function participants() {
  const names = new Set();
  document.querySelectorAll('[data-participant-id]').forEach((el) => {
    const n = el.querySelector('[data-self-name]')?.getAttribute('data-self-name') ||
              (el.innerText || '').split('\n')[0];
    if (n && n.length < 60) names.add(n.trim());
  });
  document.querySelectorAll('[role="listitem"][aria-label]').forEach((el) => {
    const n = el.getAttribute('aria-label');
    if (n && n.length < 60) names.add(n.trim());
  });
  return Array.from(names).filter((n) => n && !/^(you|presentation)$/i.test(n));
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type === 'captions-start') reply(startCaptions());
  else if (msg.type === 'captions-stop') reply(stopCaptions());
  else if (msg.type === 'participants') reply({ names: participants() });
});
