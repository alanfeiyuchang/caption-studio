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
let cropMode = false;
let cropSizeBefore = null;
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
  undoStack.push(JSON.stringify({
    style: doc.style, captions: doc.captions, transform: doc.transform,
  }));
  if (undoStack.length > 60) undoStack.shift();
}
function undo() {
  const prev = undoStack.pop();
  if (!prev) return status('nothing to undo');
  const state = JSON.parse(prev);
  doc.style = state.style;
  doc.captions = state.captions;
  if (state.transform) doc.transform = state.transform;
  fillStyle();
  fillFrame();
  syncCanvas();
  buildRows();
  markDirty();
}

/* ---------------------------------------------------------------- transform
 *
 * Order is trim → crop → rotate, matching config.default_transform() and
 * renderer.source_chain() in Python. Crop is in source pixels on the unrotated
 * frame — the frame you're looking at when you draw the box.
 *
 * Caption x/y are in OUTPUT pixels, so the canvas is the output frame and the
 * existing layout maths needs no idea any of this happened. Caption times stay
 * in source seconds; the trim is applied when rendering and exporting, so
 * moving it never rewrites the transcript.
 */
function tf() {
  if (!doc.transform) {
    doc.transform = {
      trim: { start: 0, end: null },
      rotate: 0,
      crop: { x: 0, y: 0, w: doc.source.width, h: doc.source.height },
    };
  }
  return doc.transform;
}

function cropRect() {
  const c = tf().crop, W = doc.source.width, H = doc.source.height;
  const x = Math.max(0, Math.min(Math.round(c.x), W - 2));
  const y = Math.max(0, Math.min(Math.round(c.y), H - 2));
  return {
    x, y,
    w: Math.max(2, Math.min(Math.round(c.w), W - x)),
    h: Math.max(2, Math.min(Math.round(c.h), H - y)),
  };
}

function outputSize() {
  const c = cropRect();
  return (tf().rotate % 180) ? [c.h, c.w] : [c.w, c.h];
}

function trimWindow() {
  const dur = doc.source.duration || 0;
  const t = tf().trim || {};
  const start = Math.max(0, Math.min(+t.start || 0, dur));
  const raw = (t.end === null || t.end === undefined || t.end === '') ? dur : +t.end;
  return [start, Math.max(start + 0.05, Math.min(raw, dur))];
}

/* Caption positions are in output pixels, so changing the output frame would
   strand them outside it — a crop to 540 wide leaves an x of 960 off the edge,
   and the caption silently disappears from the render. Rescale them with the
   frame instead, so they keep roughly the spot they were placed in.
   Font size is deliberately left alone; it's one control away and compounding
   it across repeated edits does more harm than good. */
function remapPositions(oldW, oldH) {
  const [w, h] = outputSize();
  if (!oldW || !oldH || (oldW === w && oldH === h)) return;
  const sx = w / oldW, sy = h / oldH;
  const move = target => {
    if (target.x !== undefined && target.x !== null) target.x = Math.round(target.x * sx);
    if (target.y !== undefined && target.y !== null) target.y = Math.round(target.y * sy);
  };
  move(doc.style);
  doc.captions.forEach(move);
  fillStyle();
  buildRows();
}

/* Even numbers only: libx264 refuses odd dimensions in yuv420p, and finding
   that out three minutes into a render is a poor use of anyone's afternoon. */
function setCrop(x, y, w, h) {
  const even = v => Math.max(2, Math.round(v / 2) * 2);
  const W = doc.source.width, H = doc.source.height;
  const c = tf().crop;
  c.w = Math.min(even(w), W);
  c.h = Math.min(even(h), H);
  c.x = Math.max(0, Math.min(even(x), W - c.w));
  c.y = Math.max(0, Math.min(even(y), H - c.h));
  fillFrame();
  syncCanvas();
  markDirty();
}

function setTrim(start, end) {
  const t = tf().trim || (tf().trim = { start: 0, end: null });
  const dur = doc.source.duration || 0;
  const currentEnd = (t.end === null || t.end === undefined) ? dur : +t.end;
  if (start !== null) t.start = Math.max(0, Math.min(start, currentEnd - 0.05));
  if (end !== null) t.end = Math.min(dur, Math.max(end, (+t.start || 0) + 0.05));
  fillFrame();
  markDirty();
}

/* The canvas has to fit the height the layout left it, and CSS can't do it on
   its own: `.stage` shrink-wraps the canvas so the canvas can be covered by the
   video behind it, which leaves `.stage` with an indefinite height, against
   which a percentage max-height resolves to nothing. So cap it in pixels. */
function fitStage() {
  const wrap = document.querySelector('.stagewrap');
  if (!wrap) return;
  const room = wrap.clientHeight;
  canvas.style.maxHeight = room > 0 ? `${room}px` : '';
}

/* In crop mode the canvas shows the whole uncropped source — you cannot choose
   a crop while looking at the result of one. */
function syncCanvas() {
  if (cropMode) {
    canvas.width = doc.source.width;
    canvas.height = doc.source.height;
  } else {
    const [w, h] = outputSize();
    canvas.width = w;
    canvas.height = h;
  }
  fitStage();
}

window.addEventListener('resize', fitStage);

function setCropMode(on) {
  cropMode = !!on;
  $('stage').classList.toggle('cropping', cropMode);
  $('btnCropMode').textContent = cropMode ? 'Done' : 'Adjust';
  $('hintDefault').hidden = cropMode;
  $('hintCrop').hidden = !cropMode;
  drag = null;
  syncCanvas();
}

function drawFrame() {
  const c = cropRect(), [ow, oh] = outputSize(), rot = tf().rotate;
  ctx.save();
  // Mirrors transpose=1 (90° clockwise) / transpose=2 (counter-clockwise).
  if (rot === 90) { ctx.translate(ow, 0); ctx.rotate(Math.PI / 2); }
  else if (rot === 180) { ctx.translate(ow, oh); ctx.rotate(Math.PI); }
  else if (rot === 270) { ctx.translate(0, oh); ctx.rotate(-Math.PI / 2); }
  try { ctx.drawImage(video, c.x, c.y, c.w, c.h, 0, 0, c.w, c.h); } catch (_) {}
  ctx.restore();
}

function cropHandles(c) {
  return [
    { id: 'nw', x: c.x, y: c.y },
    { id: 'n', x: c.x + c.w / 2, y: c.y },
    { id: 'ne', x: c.x + c.w, y: c.y },
    { id: 'e', x: c.x + c.w, y: c.y + c.h / 2 },
    { id: 'se', x: c.x + c.w, y: c.y + c.h },
    { id: 's', x: c.x + c.w / 2, y: c.y + c.h },
    { id: 'sw', x: c.x, y: c.y + c.h },
    { id: 'w', x: c.x, y: c.y + c.h / 2 },
  ];
}

function drawCropUI() {
  const c = cropRect(), W = canvas.width, H = canvas.height;
  ctx.save();
  ctx.fillStyle = 'rgba(0,0,0,0.58)';
  ctx.beginPath();
  ctx.rect(0, 0, W, H);
  ctx.rect(c.x, c.y, c.w, c.h);
  ctx.fill('evenodd');

  ctx.strokeStyle = 'rgba(255,255,255,0.32)';
  ctx.lineWidth = Math.max(1, W / 1400);
  for (let i = 1; i < 3; i++) {
    const gx = c.x + c.w * i / 3, gy = c.y + c.h * i / 3;
    ctx.beginPath(); ctx.moveTo(gx, c.y); ctx.lineTo(gx, c.y + c.h); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(c.x, gy); ctx.lineTo(c.x + c.w, gy); ctx.stroke();
  }

  ctx.strokeStyle = '#fff';
  ctx.lineWidth = Math.max(2, W / 700);
  ctx.strokeRect(c.x, c.y, c.w, c.h);

  const r = Math.max(8, W / 130);
  ctx.fillStyle = '#fff';
  cropHandles(c).forEach(h => ctx.fillRect(h.x - r / 2, h.y - r / 2, r, r));
  ctx.restore();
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
  if (!doc) return requestAnimationFrame(paint);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const t = video.currentTime;

  if (cropMode) {
    try { ctx.drawImage(video, 0, 0, canvas.width, canvas.height); } catch (_) {}
    drawCropUI();
  } else {
    drawFrame();
    const idx = (drag && drag.idx !== undefined) ? drag.idx : activeAt(t);
    if (idx >= 0) drawCaption(doc.captions[idx]);
    if (idx !== activeIdx) { activeIdx = idx; highlight(); }
  }

  syncMusic();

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
    const h = outputSize()[1];
    const spot = { top: 0.045, middle: 0.45, bottom: 0.82 }[btn.dataset.place];
    doc.style.y = Math.round(h * spot);
    $('y').value = doc.style.y;
    markDirty();
  }));
}

/* ---------------------------------------------------------------- audio
 *
 * The preview mixes the same two sources the renderer does: the video's own
 * audio at `originalVolume`, and a music bed laid against the *output*
 * timeline — so it starts where the trim starts, not where the source does.
 */
const musicEl = $('music');
let musicPlayWarned = false;   // one warning per session, not one per frame

function audio() {
  if (!doc.audio) doc.audio = { originalVolume: 1, music: null };
  return doc.audio;
}

/* Shows the level as a percentage, and calls out silence explicitly. "Why can't
   I hear the music" has exactly one common answer, and it should be readable
   without opening a console. */
function showLevel(id, value) {
  const out = $(id);
  if (!out) return;
  const pct = Math.round((+value || 0) * 100);
  out.textContent = pct === 0 ? 'silent' : `${pct}%`;
  out.classList.toggle('silent', pct === 0 || pct < 5);
}

function applyLevels() {
  const a = audio();
  video.volume = Math.max(0, Math.min(1, +a.originalVolume || 0));
  // The <audio> element can't exceed 1.0; the render honours the real number,
  // so a boost above 1 previews at unity rather than silently clipping here.
  musicEl.volume = a.music ? Math.max(0, Math.min(1, +a.music.volume || 0)) : 0;
  musicEl.loop = !!(a.music && a.music.loop);
  showLevel('origVolumeOut', a.originalVolume);
  showLevel('musicVolumeOut', a.music ? a.music.volume : 0);
}

/* Keeps the bed lined up with the playhead without seeking every frame — a
   constant stream of seeks makes the audio stutter and never settles. */
function syncMusic() {
  const a = audio();
  if (!a.music) { if (!musicEl.paused) musicEl.pause(); return; }
  const [start, end] = trimWindow();
  const t = video.currentTime;
  const inside = t >= start - 0.01 && t <= end;

  if (!inside || video.paused) {
    if (!musicEl.paused) musicEl.pause();
    return;
  }
  let want = t - start;
  if (a.music.loop && musicEl.duration > 0.1) want %= musicEl.duration;
  if (Math.abs(musicEl.currentTime - want) > 0.3 && Number.isFinite(want)) {
    musicEl.currentTime = Math.max(0, want);
  }
  // Don't swallow the rejection. Browsers block audible playback without a user
  // gesture, and a silent catch turns that into "the music feature is broken".
  if (musicEl.paused) {
    musicEl.play().catch(err => {
      if (musicPlayWarned) return;
      musicPlayWarned = true;
      status('music blocked by the browser — click the video, then Play', 'bad');
      toast(`The browser refused to start the music: ${err.name}.\n\n`
          + 'Audible playback needs a click on the page first. Click anywhere '
          + 'on the video and press Play again.');
    });
  }
}

/* paint() drives this every frame for smoothness, but requestAnimationFrame is
   suspended while the tab is in the background — and the <video> keeps playing
   regardless. Without a second, timer-driven caller the bed silently stops (or
   never starts) the moment you switch tabs. setInterval keeps running. */
setInterval(() => { if (doc) syncMusic(); }, 250);

function fillAudio() {
  const a = audio();
  $('origVolume').value = a.originalVolume;
  $('muteOriginal').checked = +a.originalVolume === 0;
  const has = !!a.music;
  document.querySelectorAll('[data-music]').forEach(el => { el.hidden = !has; });
  $('musicName').textContent = has
    ? `${a.music.file} — plays from the trim start.`
    : 'No music added.';
  if (has) {
    $('musicVolume').value = a.music.volume;
    $('musicLoop').checked = !!a.music.loop;
    $('musicFadeIn').value = a.music.fadeIn ?? 0;
    $('musicFadeOut').value = a.music.fadeOut ?? 0;
    if (!musicEl.src) musicEl.src = '/music?v=' + Date.now();
  } else {
    musicEl.removeAttribute('src');
    musicEl.load();
  }
  applyLevels();
}

function bindAudio() {
  $('origVolume').addEventListener('input', () => {
    audio().originalVolume = +$('origVolume').value;
    $('muteOriginal').checked = +$('origVolume').value === 0;
    applyLevels(); markDirty();
  });
  $('muteOriginal').addEventListener('change', () => {
    const a = audio();
    // Remember the level being muted, so unmuting doesn't guess.
    if ($('muteOriginal').checked) { a._was = a.originalVolume || 1; a.originalVolume = 0; }
    else { a.originalVolume = a._was || 1; }
    $('origVolume').value = a.originalVolume;
    applyLevels(); markDirty();
  });

  $('btnPickMusic').onclick = () => $('musicFile').click();
  $('musicFile').addEventListener('change', async () => {
    const file = $('musicFile').files[0];
    if (!file) return;
    status('uploading music…', 'busy');
    try {
      const response = await fetch('/api/music', {
        method: 'POST',
        headers: { 'X-Filename': file.name, 'content-type': 'application/octet-stream' },
        body: await file.arrayBuffer(),
      });
      if (!response.ok) throw new Error(await response.text());
      const payload = await response.json();
      audio().music = payload.music;
      musicEl.src = '/music?v=' + Date.now();
      fillAudio();
      status(`music added: ${payload.originalName}`, 'ok');
    } catch (err) {
      status('music upload failed', 'bad');
      toast(String(err));
    }
    $('musicFile').value = '';
  });

  $('btnMusicRemove').onclick = async () => {
    if (!audio().music) return;
    await fetch('/api/music/remove', { method: 'POST' });
    audio().music = null;
    fillAudio();
    status('music removed', 'ok');
  };

  $('musicVolume').addEventListener('input', () => {
    audio().music.volume = +$('musicVolume').value; applyLevels(); markDirty();
  });
  $('musicLoop').addEventListener('change', () => {
    audio().music.loop = $('musicLoop').checked; applyLevels(); markDirty();
  });
  ['musicFadeIn', 'musicFadeOut'].forEach(id =>
    $(id).addEventListener('input', () => {
      audio().music[id === 'musicFadeIn' ? 'fadeIn' : 'fadeOut'] = +$(id).value;
      markDirty();
    }));
}

/* ---------------------------------------------------------------- frame ui */
function fillFrame() {
  const c = cropRect(), [ow, oh] = outputSize(), [start, end] = trimWindow();
  $('cropX').value = c.x; $('cropY').value = c.y;
  $('cropW').value = c.w; $('cropH').value = c.h;
  $('rotateLabel').textContent = `${tf().rotate}°`;
  $('trimStart').value = +start.toFixed(2);
  $('trimEnd').value = +end.toFixed(2);
  $('outInfo').textContent =
    `Output ${ow} × ${oh} · ${(end - start).toFixed(2)}s. Caption X/Y are in these pixels.`;

  const dur = doc.source.duration || 1;
  $('trimKeep').style.left = `${(start / dur) * 100}%`;
  $('trimKeep').style.width = `${((end - start) / dur) * 100}%`;
}

function bindFrame() {
  document.querySelectorAll('[data-rotate]').forEach(btn => btn.addEventListener('click', () => {
    snapshot();
    const before = outputSize();
    tf().rotate = ((tf().rotate + Number(btn.dataset.rotate)) % 360 + 360) % 360;
    remapPositions(...before);
    fillFrame();
    syncCanvas();
    markDirty();
  }));

  ['cropX', 'cropY', 'cropW', 'cropH'].forEach(id =>
    $(id).addEventListener('change', () => {
      snapshot();
      const before = outputSize();
      setCrop(+$('cropX').value, +$('cropY').value, +$('cropW').value, +$('cropH').value);
      remapPositions(...before);
    }));

  $('btnCropMode').onclick = () => setCropMode(!cropMode);
  $('btnCropReset').onclick = () => {
    snapshot();
    const before = outputSize();
    setCrop(0, 0, doc.source.width, doc.source.height);
    remapPositions(...before);
  };

  $('trimStart').addEventListener('change', () => {
    snapshot(); setTrim(+$('trimStart').value, null);
  });
  $('trimEnd').addEventListener('change', () => {
    snapshot(); setTrim(null, +$('trimEnd').value);
  });
  $('btnTrimIn').onclick = () => { snapshot(); setTrim(video.currentTime, null); };
  $('btnTrimOut').onclick = () => { snapshot(); setTrim(null, video.currentTime); };
  $('btnTrimReset').onclick = () => {
    snapshot();
    tf().trim = { start: 0, end: null };
    fillFrame();
    markDirty();
  };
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

function beginCropDrag(event) {
  const point = toVideoCoords(event);
  const box = cropRect();
  const reach = Math.max(20, canvas.width / 55);
  const near = cropHandles(box)
    .map(h => ({ h, d: Math.hypot(h.x - point.x, h.y - point.y) }))
    .filter(o => o.d <= reach)
    .sort((a, b) => a.d - b.d)[0];

  snapshot();
  // Captured once per gesture, not per move — remapping on every pointermove
  // would compound the rescale and send the captions into orbit.
  cropSizeBefore = outputSize();
  // Handles win over the body — they sit on the border, where the two regions
  // overlap, and grabbing an edge should always mean resize.
  if (near) drag = { crop: near.h.id, from: point, box };
  else if (point.x >= box.x && point.x <= box.x + box.w &&
           point.y >= box.y && point.y <= box.y + box.h) {
    drag = { crop: 'move', from: point, box };
  } else {
    drag = { crop: 'new', from: point, box };
  }
  canvas.setPointerCapture(event.pointerId);
}

function moveCropDrag(event) {
  const point = toVideoCoords(event);
  const W = doc.source.width, H = doc.source.height;
  const b = drag.box, id = drag.crop;
  const dx = point.x - drag.from.x, dy = point.y - drag.from.y;
  const MIN = 16;
  let { x, y, w, h } = b;

  if (id === 'move') {
    x = Math.max(0, Math.min(b.x + dx, W - b.w));
    y = Math.max(0, Math.min(b.y + dy, H - b.h));
  } else if (id === 'new') {
    x = Math.max(0, Math.min(drag.from.x, point.x));
    y = Math.max(0, Math.min(drag.from.y, point.y));
    w = Math.min(Math.abs(point.x - drag.from.x), W - x);
    h = Math.min(Math.abs(point.y - drag.from.y), H - y);
  } else {
    if (id.includes('w')) { const nx = Math.max(0, Math.min(b.x + dx, b.x + b.w - MIN)); w = b.x + b.w - nx; x = nx; }
    if (id.includes('e')) { w = Math.max(MIN, Math.min(b.w + dx, W - b.x)); }
    if (id.includes('n')) { const ny = Math.max(0, Math.min(b.y + dy, b.y + b.h - MIN)); h = b.y + b.h - ny; y = ny; }
    if (id.includes('s')) { h = Math.max(MIN, Math.min(b.h + dy, H - b.y)); }
  }
  setCrop(x, y, Math.max(MIN, w), Math.max(MIN, h));
}

canvas.addEventListener('pointerdown', event => {
  if (cropMode) return beginCropDrag(event);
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
  if (drag.crop) return moveCropDrag(event);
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
  canvas.addEventListener(type, () => {
    if (drag && drag.crop && cropSizeBefore) remapPositions(...cropSizeBefore);
    cropSizeBefore = null;
    drag = null;
    canvas.classList.remove('dragging');
  }));

/* ---------------------------------------------------------------- transport */
$('btnPlay').onclick = () => { musicPlayWarned = false; video.paused ? video.play() : video.pause(); };
video.addEventListener('play', () => { $('btnPlay').textContent = 'Pause'; });
video.addEventListener('pause', () => { $('btnPlay').textContent = 'Play'; musicEl.pause(); });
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
  if (event.code === 'Escape' && cropMode) { event.preventDefault(); return setCropMode(false); }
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
  fillFrame();
  fillAudio();
  syncCanvas();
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
  const [ow, oh] = outputSize();
  $('dims').textContent =
    `Coordinates are in output pixels (${ow} × ${oh}). Y is the top of the text block.`;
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

  tf();
  syncCanvas();

  fillSelect($('fontFamily'), fonts.families.map(f => [f, f]), doc.style.fontFamily);
  fillSelect($('targetLang'), Object.entries(meta.languages), (doc.language || {}).target);
  fillSelect($('engine'), meta.engines.map(e => [e, e]), meta.engines.includes('claude') ? 'claude' : meta.engines[0]);
  fillSelect($('model'), meta.models.map(m => [m, m]), 'medium');

  fillStyle();
  bindStyle();
  fillFrame();
  bindFrame();
  fillAudio();
  bindAudio();
  buildRows();
  showHeader();
  status('ready');
  paint();
})();
