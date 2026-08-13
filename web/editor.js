/* caption studio — editor.
 *
 * The canvas preview mirrors captionstudio/layout.py and renderer.py exactly:
 * same wrap, same anchor, same stroke maths. If you change one, change both.
 */

const $ = id => document.getElementById(id);
const video = $('video');
const canvas = $('overlay');
const ctx = canvas.getContext('2d');

let doc = null;
let meta = { engines: [], models: [], languages: {} };
let activeIdx = -1;
let drag = null;
let dirty = false;
const undoStack = [];

const STYLE_NUM = ['fontSize', 'outlineWidth', 'shadowOpacity', 'shadowOffset',
  'boxOpacity', 'boxPadding', 'boxRadius', 'x', 'y', 'maxCharsPerLine', 'lineSpacing'];
const STYLE_TEXT = ['fontFamily', 'textColor', 'mode', 'outlineColor', 'boxColor', 'align'];
const STYLE_BOOL = ['bold', 'italic'];

/* ---------------------------------------------------------------- status */
let statusTimer = null;
function status(msg, cls = '') {
  const el = $('status');
  el.textContent = msg;
  el.className = cls;
  clearTimeout(statusTimer);
  if (cls === 'ok') statusTimer = setTimeout(() => { if (!dirty) status('ready'); }, 4000);
}
function markDirty() { dirty = true; status('unsaved changes'); }

function toast(text) {
  $('toastBody').textContent = text;
  $('toast').hidden = false;
}
$('toastClose').onclick = () => { $('toast').hidden = true; };

/* ---------------------------------------------------------------- undo */
function snapshot() {
  undoStack.push(JSON.stringify({ style: doc.style, captions: doc.captions }));
  if (undoStack.length > 60) undoStack.shift();
}
function undo() {
  const prev = undoStack.pop();
  if (!prev) return status('nothing to undo');
  const state = JSON.parse(prev);
  doc.style = state.style;
  doc.captions = state.captions;
  fillStyle();
  buildRows();
  markDirty();
}

/* ---------------------------------------------------------------- layout */
/* Mirrors layout.wrap() in Python. */
function wrap(text, maxChars) {
  maxChars = Math.max(1, parseInt(maxChars, 10) || 1);
  const out = [];
  for (const para of String(text).split('\n')) {
    const words = para.split(/\s+/).filter(Boolean);
    if (!words.length) { out.push(''); continue; }
    let line = words[0];
    for (let i = 1; i < words.length; i++) {
      const word = words[i];
      if (line.length + 1 + word.length <= maxChars) line += ' ' + word;
      else { out.push(line); line = word; }
    }
    out.push(line);
  }
  return out;
}

const prop = (cap, key) =>
  (cap[key] === undefined || cap[key] === null) ? doc.style[key] : cap[key];

function fontString(size) {
  const s = doc.style;
  return `${s.italic ? 'italic ' : ''}${s.bold ? 'bold ' : ''}${size}px "${s.fontFamily}", sans-serif`;
}

function metrics(cap) {
  const s = doc.style;
  const size = +prop(cap, 'fontSize');
  const lines = wrap(cap.text, prop(cap, 'maxCharsPerLine'));
  ctx.font = fontString(size);
  const widths = lines.map(l => ctx.measureText(l).width);
  const blockW = widths.length ? Math.max(...widths) : 0;
  const lineH = size * (+s.lineSpacing);
  const blockH = lineH * lines.length;
  const x = +prop(cap, 'x'), y = +prop(cap, 'y'), align = prop(cap, 'align');
  const left = align === 'center' ? x - blockW / 2 : align === 'right' ? x - blockW : x;
  return { size, lines, lineH, blockW, blockH, x, y, left, align };
}

function rgba(hex, alpha) {
  const h = String(hex).replace('#', '');
  const full = h.length === 3 ? h.split('').map(c => c + c).join('') : h;
  const n = parseInt(full, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}

/* Mirrors renderer.draw_caption() in Python. */
function drawCaption(cap) {
  const s = doc.style;
  const m = metrics(cap);
  ctx.save();
  ctx.font = fontString(m.size);
  ctx.textBaseline = 'top';
  ctx.textAlign = m.align === 'center' ? 'center' : m.align === 'right' ? 'right' : 'left';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;

  if (s.mode === 'box') {
    const pad = +s.boxPadding;
    ctx.fillStyle = rgba(s.boxColor, +s.boxOpacity);
    ctx.beginPath();
    ctx.roundRect(m.left - pad, m.y - pad, m.blockW + pad * 2, m.blockH + pad * 2, +s.boxRadius);
    ctx.fill();
  }

  const stroke = +s.outlineWidth;
  m.lines.forEach((line, i) => {
    const ly = m.y + i * m.lineH;
    if (s.mode === 'outline' && +s.shadowOpacity > 0) {
      const off = +s.shadowOffset;
      const shade = rgba(s.shadowColor || '#000000', +s.shadowOpacity);
      ctx.strokeStyle = shade;
      ctx.fillStyle = shade;
      ctx.lineWidth = stroke * 2;
      if (stroke > 0) ctx.strokeText(line, m.x + off, ly + off);
      ctx.fillText(line, m.x + off, ly + off);
    }
    if (s.mode === 'outline' && stroke > 0) {
      ctx.strokeStyle = s.outlineColor;
      ctx.lineWidth = stroke * 2;
      ctx.strokeText(line, m.x, ly);
    }
    ctx.fillStyle = s.textColor;
    ctx.fillText(line, m.x, ly);
  });
  ctx.restore();
}

function activeAt(t) {
  return doc.captions.findIndex(c => t >= c.start && t < c.end && (c.text || '').trim());
}

function paint() {
  if (!doc) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const t = video.currentTime;
  const idx = drag ? drag.idx : activeAt(t);
  if (idx >= 0) drawCaption(doc.captions[idx]);
  if (idx !== activeIdx) { activeIdx = idx; highlight(); }
  const dur = video.duration || doc.source.duration || 0;
  $('clock').textContent = `${t.toFixed(2)} / ${dur.toFixed(2)}`;
  if (dur) $('scrub').value = Math.round((t / dur) * 1000);
  requestAnimationFrame(paint);
}

function highlight() {
  const rows = $('rows').children;
  for (let i = 0; i < rows.length; i++) rows[i].classList.toggle('active', i === activeIdx);
}

/* ---------------------------------------------------------------- panel */
function fillStyle() {
  [...STYLE_NUM, ...STYLE_TEXT].forEach(k => { if ($(k)) $(k).value = doc.style[k]; });
  STYLE_BOOL.forEach(k => { if ($(k)) $(k).checked = !!doc.style[k]; });
  document.querySelectorAll('[data-mode]').forEach(el => {
    el.hidden = el.dataset.mode !== doc.style.mode;
  });
}

function bindStyle() {
  STYLE_NUM.forEach(k => $(k) && $(k).addEventListener('input', () => {
    const v = parseFloat($(k).value);
    if (!Number.isNaN(v)) { doc.style[k] = v; markDirty(); }
  }));
  STYLE_TEXT.forEach(k => $(k) && $(k).addEventListener('input', () => {
    doc.style[k] = $(k).value;
    if (k === 'mode') fillStyle();
    markDirty();
  }));
  STYLE_BOOL.forEach(k => $(k) && $(k).addEventListener('change', () => {
    doc.style[k] = $(k).checked; markDirty();
  }));
  document.querySelectorAll('[data-place]').forEach(btn => btn.addEventListener('click', () => {
    snapshot();
    const h = doc.source.height;
    const spot = { top: 0.045, middle: 0.45, bottom: 0.82 }[btn.dataset.place];
    doc.style.y = Math.round(h * spot);
    $('y').value = doc.style.y;
    markDirty();
  }));
}

/* ---------------------------------------------------------------- table */
function buildRows() {
  const body = $('rows');
  body.innerHTML = '';
  doc.captions.forEach((cap, i) => body.appendChild(buildRow(cap, i)));
  $('capCount').textContent =
    `${doc.captions.length} lines · ${doc.captions.filter(c => (c.text || '').trim()).length} with text`;
  highlight();
}

function buildRow(cap, i) {
  const tr = document.createElement('tr');

  const jump = document.createElement('td');
  const jumpBtn = document.createElement('button');
  jumpBtn.className = 'jump'; jumpBtn.textContent = '▶'; jumpBtn.title = 'Jump here';
  jumpBtn.onclick = () => { video.currentTime = cap.start + 0.01; };
  jump.appendChild(jumpBtn);
  tr.appendChild(jump);

  tr.appendChild(timeCell(cap, 'start'));
  tr.appendChild(timeCell(cap, 'end'));

  const textCell = document.createElement('td');
  const area = document.createElement('textarea');
  area.value = cap.text || '';
  area.rows = 1;
  area.addEventListener('focus', snapshot, { once: false });
  area.addEventListener('input', () => { cap.text = area.value; markDirty(); });
  textCell.appendChild(area);
  if (cap.source && cap.source !== cap.text) {
    const src = document.createElement('div');
    src.className = 'src';
    src.textContent = cap.source;
    textCell.appendChild(src);
  }
  tr.appendChild(textCell);

  ['fontSize', 'x', 'y'].forEach(key => tr.appendChild(overrideCell(cap, key)));

  const del = document.createElement('td');
  const delBtn = document.createElement('button');
  delBtn.className = 'del'; delBtn.textContent = '✕'; delBtn.title = 'Delete';
  delBtn.onclick = () => { snapshot(); doc.captions.splice(i, 1); buildRows(); markDirty(); };
  del.appendChild(delBtn);
  tr.appendChild(del);

  return tr;
}

function timeCell(cap, key) {
  const td = document.createElement('td');
  td.className = 'w-time';
  const input = document.createElement('input');
  input.type = 'number'; input.step = '0.05'; input.value = cap[key];
  input.addEventListener('focus', snapshot);
  input.addEventListener('input', () => {
    const v = parseFloat(input.value);
    if (!Number.isNaN(v)) { cap[key] = v; markDirty(); }
  });
  td.appendChild(input);
  return td;
}

function overrideCell(cap, key) {
  const td = document.createElement('td');
  td.className = 'w-ovr';
  const input = document.createElement('input');
  input.type = 'number'; input.step = '1';
  input.dataset.key = key;
  input.placeholder = doc.style[key];
  input.title = 'Overrides this caption only — blank inherits the global value';
  input.value = (cap[key] === undefined || cap[key] === null) ? '' : cap[key];
  input.addEventListener('focus', snapshot);
  input.addEventListener('input', () => {
    if (input.value === '') delete cap[key];
    else {
      const v = parseFloat(input.value);
      if (!Number.isNaN(v)) cap[key] = v;
    }
    markDirty();
  });
  td.appendChild(input);
  return td;
}

function syncOverrides(idx) {
  const row = $('rows').children[idx];
  if (!row) return;
  const cap = doc.captions[idx];
  row.querySelectorAll('input[data-key]').forEach(input => {
    const v = cap[input.dataset.key];
    input.value = (v === undefined || v === null) ? '' : v;
  });
}

/* ---------------------------------------------------------------- drag */
function toVideoCoords(event) {
  const rect = canvas.getBoundingClientRect();
  const scale = canvas.width / rect.width;
  return { x: (event.clientX - rect.left) * scale, y: (event.clientY - rect.top) * scale };
}

canvas.addEventListener('pointerdown', event => {
  const idx = activeAt(video.currentTime);
  if (idx < 0) return;
  const point = toVideoCoords(event);
  const m = metrics(doc.captions[idx]);
  const pad = doc.style.mode === 'box' ? +doc.style.boxPadding : 10;
  if (point.x < m.left - pad || point.x > m.left + m.blockW + pad ||
      point.y < m.y - pad || point.y > m.y + m.blockH + pad) return;
  snapshot();
  drag = { idx, from: point, x0: +prop(doc.captions[idx], 'x'), y0: +prop(doc.captions[idx], 'y') };
  canvas.classList.add('dragging');
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener('pointermove', event => {
  if (!drag) return;
  const point = toVideoCoords(event);
  const nx = Math.round(drag.x0 + point.x - drag.from.x);
  const ny = Math.round(drag.y0 + point.y - drag.from.y);
  if (event.shiftKey) {
    doc.style.x = nx; doc.style.y = ny;
    $('x').value = nx; $('y').value = ny;
  } else {
    Object.assign(doc.captions[drag.idx], { x: nx, y: ny });
    syncOverrides(drag.idx);
  }
  markDirty();
});

['pointerup', 'pointercancel'].forEach(type =>
  canvas.addEventListener(type, () => { drag = null; canvas.classList.remove('dragging'); }));

/* ---------------------------------------------------------------- transport */
$('btnPlay').onclick = () => video.paused ? video.play() : video.pause();
video.addEventListener('play', () => { $('btnPlay').textContent = 'Pause'; });
video.addEventListener('pause', () => { $('btnPlay').textContent = 'Play'; });
$('scrub').addEventListener('input', () => {
  if (video.duration) video.currentTime = ($('scrub').value / 1000) * video.duration;
});

document.addEventListener('keydown', event => {
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName);
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z') {
    event.preventDefault(); return undo();
  }
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
    event.preventDefault(); return save();
  }
  if (typing) return;
  if (event.code === 'Space') { event.preventDefault(); video.paused ? video.play() : video.pause(); }
  if (event.code === 'ArrowLeft') { event.preventDefault(); video.currentTime = Math.max(0, video.currentTime - 1); }
  if (event.code === 'ArrowRight') { event.preventDefault(); video.currentTime += 1; }
});

/* ---------------------------------------------------------------- jobs */
async function runJob(path, body, label) {
  status(`${label}…`, 'busy');
  setBusy(true);
  try {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload.job) throw new Error(payload.error || await response.text());

    while (true) {
      await new Promise(r => setTimeout(r, 900));
      const job = await (await fetch(`/api/job/${payload.job}`)).json();
      if (job.state === 'running') continue;
      if (job.state === 'failed') {
        status(`${label} failed`, 'bad');
        toast(job.error + '\n\n' + (job.log || ''));
      } else {
        status(`${label} done`, 'ok');
        if (job.log && job.log.trim()) toast(job.log.trim());
      }
      return job;
    }
  } catch (err) {
    status(`${label} failed`, 'bad');
    toast(String(err));
  } finally {
    setBusy(false);
  }
}

function setBusy(busy) {
  ['btnSave', 'btnExport', 'btnRender', 'btnTranslate', 'btnCapture']
    .forEach(id => { if ($(id)) $(id).disabled = busy; });
}

async function save() {
  status('saving…', 'busy');
  const response = await fetch('/api/save', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(doc),
  });
  if (!response.ok) { status('save failed', 'bad'); toast(await response.text()); return false; }
  dirty = false;
  status('saved', 'ok');
  return true;
}

async function reload() {
  doc = await (await fetch('/api/project')).json();
  fillStyle();
  buildRows();
  showHeader();
}

$('btnSave').onclick = save;

$('btnExport').onclick = async () => {
  if (!await save()) return;
  status('exporting…', 'busy');
  const response = await fetch('/api/export', { method: 'POST' });
  const payload = await response.json().catch(() => ({}));
  if (response.ok) { status('subtitles exported', 'ok'); toast('wrote ' + (payload.files || []).join(', ')); }
  else { status('export failed', 'bad'); }
};

$('btnRender').onclick = async () => {
  if (!await save()) return;
  await runJob('/api/render', {}, 'rendering');
};

$('btnTranslate').onclick = async () => {
  if (!await save()) return;
  await runJob('/api/translate',
    { engine: $('engine').value, target: $('targetLang').value }, 'translating');
  await reload();
};

$('btnCapture').onclick = async () => {
  if (!confirm('Re-capture replaces every caption with a fresh transcript. Continue?')) return;
  if (!await save()) return;
  await runJob('/api/capture', { model: $('model').value }, 'capturing');
  await reload();
};

$('btnMore').onclick = () => { $('moreMenu').hidden = !$('moreMenu').hidden; };
document.addEventListener('click', event => {
  if (!event.target.closest('.menu')) $('moreMenu').hidden = true;
});

$('btnAdd').onclick = () => {
  snapshot();
  const t = video.currentTime;
  const id = Math.max(0, ...doc.captions.map(c => c.id || 0)) + 1;
  doc.captions.push({ id, start: +t.toFixed(2), end: +(t + 2).toFixed(2), text: 'New caption', source: '' });
  doc.captions.sort((a, b) => a.start - b.start);
  buildRows();
  markDirty();
};

$('btnClearOverrides').onclick = () => {
  snapshot();
  doc.captions.forEach(c => { delete c.x; delete c.y; delete c.fontSize; });
  buildRows();
  markDirty();
};

window.addEventListener('beforeunload', event => {
  if (dirty) { event.preventDefault(); event.returnValue = ''; }
});

/* ---------------------------------------------------------------- boot */
function showHeader() {
  $('projectName').textContent = doc.name;
  const langs = doc.language || {};
  const name = code => (meta.languages && meta.languages[code]) || code || '?';
  $('langs').textContent = `${name(langs.source)} → ${name(langs.target)}`;
  $('dims').textContent =
    `Coordinates are in video pixels (${doc.source.width} × ${doc.source.height}). Y is the top of the text block.`;
}

function fillSelect(select, values, selected) {
  select.innerHTML = '';
  values.forEach(([value, label]) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    if (value === selected) option.selected = true;
    select.appendChild(option);
  });
}

(async function init() {
  [doc, meta] = await Promise.all([
    (await fetch('/api/project')).json(),
    (await fetch('/api/engines')).json(),
  ]);
  const fonts = await (await fetch('/api/fonts')).json();

  canvas.width = doc.source.width;
  canvas.height = doc.source.height;

  fillSelect($('fontFamily'), fonts.families.map(f => [f, f]), doc.style.fontFamily);
  fillSelect($('targetLang'), Object.entries(meta.languages), (doc.language || {}).target);
  fillSelect($('engine'), meta.engines.map(e => [e, e]), meta.engines.includes('claude') ? 'claude' : meta.engines[0]);
  fillSelect($('model'), meta.models.map(m => [m, m]), 'medium');

  fillStyle();
  bindStyle();
  buildRows();
  showHeader();
  status('ready');
  paint();
})();
