'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

// ---------------------------------------------------------------- storage
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};
const settings = Object.assign({ sens: 1.6, scroll: 1, invert: false }, store.get('settings', {}));

// Keep the layout inside the visible area when the phone keyboard opens.
function fitViewport() {
  const h = window.visualViewport ? window.visualViewport.height : window.innerHeight;
  document.documentElement.style.setProperty('--h', h + 'px');
  window.scrollTo(0, 0);
}
if (window.visualViewport) window.visualViewport.addEventListener('resize', fitViewport);
window.addEventListener('resize', fitViewport);
fitViewport();

document.addEventListener('contextmenu', (e) => e.preventDefault());
const buzz = () => { if (navigator.vibrate) navigator.vibrate(8); };

// ------------------------------------------------------------- connection
let ws = null;
let authed = false;
let pin = null;
let retry = 0;
let retryTimer = null;

function setStatus(ok, text) {
  $('#status').classList.toggle('ok', ok);
  $('#host').textContent = text;
}

function connect() {
  clearTimeout(retryTimer);
  if (ws) { ws.onclose = null; ws.close(); }
  authed = false;
  setStatus(false, 'Connecting…');
  const sock = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');
  ws = sock;
  sock.onopen = () => sock.send(JSON.stringify({ t: 'auth', pin }));
  sock.onmessage = (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch { return; }
    if (m.t !== 'auth') return;
    if (m.ok) {
      authed = true;
      retry = 0;
      store.set('pin', pin);
      setStatus(true, m.host || 'Connected');
    } else {
      sock.onclose = null;
      sock.close();
      store.del('pin');
      showLogin(m.err === 'locked' ? 'Too many wrong PINs. Wait a minute and try again.' : 'Wrong PIN. Try again.');
    }
  };
  sock.onclose = () => {
    authed = false;
    setStatus(false, 'Can’t reach PC – retrying…');
    retryTimer = setTimeout(connect, Math.min(5000, 500 * 2 ** retry++));
  };
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && pin && (!ws || ws.readyState > 1)) connect();
});

function raw(obj) {
  if (authed && ws && ws.readyState === 1) ws.send(JSON.stringify(obj));
}
function send(obj) { flush(); raw(obj); } // keep pending movement ahead of clicks/keys

// ---------------------------------------------------------------- screens
function showLogin(err) {
  clearTimeout(retryTimer);
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
  pin = null;
  $('#remote').classList.add('hidden');
  $('#login').classList.remove('hidden');
  $('#login-err').textContent = err || '';
  $('#pin').value = '';
}
function showRemote() {
  $('#login').classList.add('hidden');
  $('#remote').classList.remove('hidden');
}
function start(p) {
  pin = p;
  showRemote();
  connect();
}

$('#pin-go').addEventListener('click', () => {
  const v = $('#pin').value.trim();
  if (!/^\d{6}$/.test(v)) { $('#login-err').textContent = 'The PIN has 6 digits.'; return; }
  start(v);
});
$('#pin').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#pin-go').click(); });

// ------------------------------------------------------- movement batching
const pend = { mx: 0, my: 0, sx: 0, sy: 0 };
let raf = 0;
const r3 = (n) => Math.round(n * 1000) / 1000;
function schedule() { if (!raf) raf = requestAnimationFrame(flush); }
function flush() {
  if (raf) { cancelAnimationFrame(raf); raf = 0; }
  if (pend.mx || pend.my) {
    raw({ t: 'move', dx: r3(pend.mx), dy: r3(pend.my) });
    pend.mx = pend.my = 0;
  }
  if (Math.abs(pend.sx) >= 0.1 || Math.abs(pend.sy) >= 0.1) {
    raw({ t: 'scroll', dx: r3(pend.sx), dy: r3(pend.sy) });
    pend.sx = pend.sy = 0;
  }
}

// --------------------------------------------------------------- touchpad
const pad = $('#pad');
let mode = null;          // null | 'one' | 'two'
let startT = 0;
let travel = 0;
let last = null;
let dragging = false;
let lastTapEnd = 0;
let lastTapPos = null;

const TAP_MAX_MS = 250;
const TAP_MAX_TRAVEL = 10;
const DOUBLE_TAP_MS = 300;

const points = (e) => Array.from(e.touches).map((t) => ({ x: t.clientX, y: t.clientY }));
const centre = (p) => ({ x: p.reduce((s, q) => s + q.x, 0) / p.length, y: p.reduce((s, q) => s + q.y, 0) / p.length });
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

pad.addEventListener('touchstart', (e) => {
  e.preventDefault();
  pad.classList.add('used');
  const p = points(e);
  const now = performance.now();
  if (!mode && p.length === 1) {
    mode = 'one';
    startT = now;
    travel = 0;
    last = { ...p[0], t: now };
    // Tap then touch again quickly = hold the left button (drag / double-click).
    if (now - lastTapEnd < DOUBLE_TAP_MS && lastTapPos && dist(p[0], lastTapPos) < 50) {
      dragging = true;
      send({ t: 'btn', b: 'left', a: 'down' });
    }
  } else if (p.length >= 2) {
    if (!mode) { startT = now; travel = 0; }
    mode = 'two';
    last = centre(p);
  }
}, { passive: false });

pad.addEventListener('touchmove', (e) => {
  e.preventDefault();
  const p = points(e);
  const now = performance.now();
  if (mode === 'one' && p.length === 1) {
    const dx = p[0].x - last.x;
    const dy = p[0].y - last.y;
    const d = Math.hypot(dx, dy);
    const speed = d / Math.max(1, now - last.t);          // px per ms
    const gain = settings.sens * (1 + Math.min(speed, 2.5) * 1.2); // pointer acceleration
    pend.mx += dx * gain;
    pend.my += dy * gain;
    travel += d;
    last = { ...p[0], t: now };
    schedule();
  } else if (mode === 'two' && p.length >= 2) {
    const c = centre(p);
    const dx = c.x - last.x;
    const dy = c.y - last.y;
    travel += Math.hypot(dx, dy);
    const k = (settings.scroll / 40) * (settings.invert ? -1 : 1); // ~40px of finger = 1 wheel notch
    pend.sx -= dx * k;
    pend.sy += dy * k;
    last = c;
    schedule();
  }
}, { passive: false });

function touchEnd(e) {
  e.preventDefault();
  const p = points(e);
  if (p.length > 0) {                   // some fingers still down
    if (mode === 'two' && p.length >= 2) last = centre(p);
    return;
  }
  const dur = performance.now() - startT;
  if (mode === 'one') {
    const tap = travel < TAP_MAX_TRAVEL && dur < TAP_MAX_MS && e.type !== 'touchcancel';
    if (dragging) {
      dragging = false;
      send({ t: 'btn', b: 'left', a: 'up' });
      lastTapEnd = 0;
    } else if (tap) {
      send({ t: 'btn', b: 'left', a: 'click' });
      buzz();
      lastTapEnd = performance.now();
      lastTapPos = last;
    } else {
      lastTapEnd = 0;
    }
  } else if (mode === 'two') {
    if (travel < TAP_MAX_TRAVEL * 1.5 && dur < 350 && e.type !== 'touchcancel') {
      send({ t: 'btn', b: 'right', a: 'click' });
      buzz();
    }
    if (dragging) { dragging = false; send({ t: 'btn', b: 'left', a: 'up' }); }
    lastTapEnd = 0;
  }
  flush();
  mode = null;
}
pad.addEventListener('touchend', touchEnd, { passive: false });
pad.addEventListener('touchcancel', touchEnd, { passive: false });

// Physical left/right buttons: hold one with a thumb and move with another finger to drag.
for (const b of $$('#buttons button')) {
  const name = b.dataset.btn;
  let down = false;
  b.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    if (down) return;
    down = true;
    b.classList.add('on');
    send({ t: 'btn', b: name, a: 'down' });
    buzz();
  });
  const release = (e) => {
    e.preventDefault();
    if (!down) return;
    down = false;
    b.classList.remove('on');
    send({ t: 'btn', b: name, a: 'up' });
  };
  b.addEventListener('pointerup', release);
  b.addEventListener('pointercancel', release);
}

// ----------------------------------------------------------------- volume
// Each press is one Windows volume step (2%). Holding − / + keeps going.
for (const b of $$('[data-vol]')) {
  const k = b.dataset.vol;
  let timer = null;
  const stop = () => { clearTimeout(timer); timer = null; b.classList.remove('on'); };
  b.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    stop();
    b.classList.add('on');
    send({ t: 'key', k, mods: [] });
    buzz();
    if (k === 'mute') return;
    const repeat = () => { send({ t: 'key', k, mods: [] }); timer = setTimeout(repeat, 90); };
    timer = setTimeout(repeat, 400);
  });
  b.addEventListener('pointerup', stop);
  b.addEventListener('pointercancel', stop);
  b.addEventListener('pointerleave', stop);
}

// --------------------------------------------------------------- keyboard
const kb = $('#keyboard');
const ta = $('#type');
const mods = new Set();
// An invisible character stays in the box so Backspace still works when it looks empty.
const SENTINEL = '​';
let prevText = SENTINEL;
let composing = false;
ta.value = SENTINEL;

function clearMods() {
  mods.clear();
  $$('[data-mod]').forEach((b) => b.classList.remove('on'));
}
function sendKey(k, extra) {
  const m = extra || [...mods];
  send({ t: 'key', k, mods: m });
  if (!extra) clearMods();
}

function typeOut(s) {
  s.split('\n').forEach((part, i) => {
    if (i > 0) sendKey('enter');
    if (!part) return;
    const chars = Array.from(part);
    if (mods.size) {                      // e.g. Ctrl + c
      chars.forEach((c) => sendKey(c.toLowerCase()));
    } else {
      send({ t: 'text', s: part });
    }
  });
}

function onInput() {
  const cur = ta.value;
  const a = Array.from(prevText);
  const b = Array.from(cur);
  let p = 0;
  while (p < a.length && p < b.length && a[p] === b[p]) p++;
  const removed = a.length - p;
  const added = b.slice(p).join('').replace(/​/g, '');
  for (let i = 0; i < removed; i++) sendKey('backspace', []);
  const wasShortcut = added && mods.size > 0;
  if (added) typeOut(added);
  prevText = cur;
  if (!composing && (wasShortcut || !cur.startsWith(SENTINEL) || cur.includes('\n') || cur.length > 80)) {
    ta.value = SENTINEL;
    prevText = SENTINEL;
  }
}
ta.addEventListener('compositionstart', () => { composing = true; });
ta.addEventListener('compositionend', () => { composing = false; onInput(); });
ta.addEventListener('input', onInput);

const HW_KEYS = {
  ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', Escape: 'esc',
  Tab: 'tab', Delete: 'delete', Home: 'home', End: 'end', PageUp: 'page_up', PageDown: 'page_down',
};
ta.addEventListener('keydown', (e) => {
  if (HW_KEYS[e.key]) { e.preventDefault(); sendKey(HW_KEYS[e.key]); }
});

// Buttons inside the keyboard panel must not close the phone keyboard.
function keepFocus(btn, fn) {
  btn.setAttribute('tabindex', '-1');
  btn.addEventListener('mousedown', (e) => e.preventDefault());
  btn.addEventListener('click', () => {
    const hadFocus = document.activeElement === ta;
    fn();
    buzz();
    if (hadFocus) ta.focus();
  });
}
$$('[data-mod]').forEach((b) => keepFocus(b, () => {
  const m = b.dataset.mod;
  if (mods.has(m)) mods.delete(m); else mods.add(m);
  b.classList.toggle('on', mods.has(m));
}));
$$('[data-key]').forEach((b) => keepFocus(b, () => sendKey(b.dataset.key)));
$$('[data-combo]').forEach((b) => keepFocus(b, () => {
  const parts = b.dataset.combo.split('+');
  sendKey(parts.pop(), parts);
}));

$('#kb-toggle').addEventListener('click', () => {
  const show = kb.classList.contains('hidden');
  kb.classList.toggle('hidden', !show);
  $('#kb-toggle').classList.toggle('on', show);
  if (show) ta.focus(); else { ta.blur(); clearMods(); }
});

// --------------------------------------------------------------- settings
function renderSettings() {
  $('#sens').value = settings.sens;
  $('#sens-v').textContent = Number(settings.sens).toFixed(1) + '×';
  $('#scroll').value = settings.scroll;
  $('#scroll-v').textContent = Number(settings.scroll).toFixed(1) + '×';
  $('#invert').checked = settings.invert;
}
function saveSettings() {
  settings.sens = parseFloat($('#sens').value);
  settings.scroll = parseFloat($('#scroll').value);
  settings.invert = $('#invert').checked;
  store.set('settings', settings);
  renderSettings();
}
['#sens', '#scroll', '#invert'].forEach((s) => $(s).addEventListener('input', saveSettings));
$('#settings-toggle').addEventListener('click', () => { renderSettings(); $('#settings').classList.remove('hidden'); });
$('#settings-close').addEventListener('click', () => $('#settings').classList.add('hidden'));
$('#forget').addEventListener('click', () => {
  store.del('pin');
  $('#settings').classList.add('hidden');
  showLogin();
});

// ------------------------------------------------------------------ start
(function init() {
  const m = location.hash.match(/pin=(\d{6})/);
  if (m) history.replaceState(null, '', location.pathname); // don't leave the PIN in the URL
  const p = m ? m[1] : store.get('pin', null);
  if (p) start(p); else showLogin();
})();
