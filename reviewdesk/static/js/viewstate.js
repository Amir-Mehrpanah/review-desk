// The viewer's layout and place, kept by the server per user (viewstate.py: GET/POST ui/state).
// The page's start reads them from the boot JSON (boot.view); every change goes through viewSet,
// which posts a discrete change at once (opts.now), a continuous one debounced (400 ms) and, when the page is hidden, by sendBeacon.
// Reply drafts (rd-replies-*) are not here: unsent text stays per browser, in localStorage.
// One-time migration: a viewer with an empty server state and the old localStorage keys posts them once.

const DELAY = 400;
let BOOT = null;
try { BOOT = JSON.parse(document.getElementById('boot').textContent); } catch (e) { /* none */ }

let project = BOOT && BOOT.project;
let data = (BOOT && BOOT.view) || {};   // the current project's state (the user's global keys included)
let pending = {};                       // keys not posted yet
let timer = 0;

const ls = (key) => { try { return localStorage.getItem(key); } catch (e) { return null; } };
const json = (key) => { try { return JSON.parse(ls(key) || 'null'); } catch (e) { return null; } };
const onOff = (key) => { const v = ls(key); return v === 'on' ? true : v === 'off' ? false : undefined; };

function finite(o, names) {
  const out = {};
  for (const n of names) if (typeof o[n] === 'number' && isFinite(o[n])) out[n] = o[n];
  return out;
}

// the place main.js takes (takePlace) <-> what the server holds
export function placeToServer(p) {
  const out = {};
  if (p.file) out.file = p.file;
  if (p.from && p.to) out.cursor = { from: p.from, to: p.to };
  if (p.scroll) out.scroll = p.scroll;
  if (p.sel) out.sel = p.sel;
  if (typeof p.list === 'number' && isFinite(p.list)) out.listScroll = p.list;
  if (p.pdf) {
    out.pdf = finite(p.pdf, ['page', 'offset', 'zoom', 'left']);
    if (typeof p.pdf.fitWidth === 'boolean') out.pdf.fitWidth = p.pdf.fitWidth;
  }
  return out;
}

export function placeFromServer(s, sideTab) {
  s = s || {};
  const c = s.cursor || {};
  return { file: s.file, from: c.from, to: c.to, scroll: s.scroll, sel: s.sel, list: s.listScroll, pdf: s.pdf, sideTab };
}

// everything the old keys hold for `id`, as ui/state keys; {} when there is nothing
function legacy(id) {
  const out = {};
  const lay = json('rd-layout');
  if (lay && lay.v === 1) out.layout = { visible: lay.visible, weights: lay.weights };
  const place = json('rd-place-' + id);
  if (place) {
    out.place = placeToServer(place);
    if (place.sideTab) out.sideTab = place.sideTab;
  }
  const toggles = {};
  for (const [k, key] of [['comments', 'rd-comments'], ['diffBars', 'rd-diff-bars'], ['diffUnderline', 'rd-diff-underline'],
                          ['statusMarks', 'rd-status-marks'], ['grounding', 'rd-grounding']]) {
    const v = onOff(key);
    if (v !== undefined) toggles[k] = v;
  }
  if (Object.keys(toggles).length) out.toggles = toggles;
  if (ls('rd-compile-level')) out.compileLevel = ls('rd-compile-level');
  if (ls('rd-theme')) out.theme = ls('rd-theme');
  const font = Number(ls('rd-editor-font'));
  if (font) out.editorFont = font;
  if (ls('rd-project')) out.project = ls('rd-project');
  return out;
}

function migrate(id) {
  const old = legacy(id);
  if (!Object.keys(old).length) return {};
  data = { ...old };
  post(id, old, false);
  return old;
}

function post(id, body, beacon) {
  const url = `/api/p/${encodeURIComponent(id)}/ui/state`;
  const text = JSON.stringify(body);
  if (beacon && navigator.sendBeacon && navigator.sendBeacon(url, new Blob([text], { type: 'application/json' }))) return;
  fetch(url, { method: 'POST', credentials: 'same-origin', keepalive: true,
               headers: { 'Content-Type': 'application/json' }, body: text }).catch(() => {});
}

if (project && !Object.keys(data).length) migrate(project);

// A reload right after a change: the beacon of the old page can arrive after the new page's request,
// so the old page also leaves its unposted keys in sessionStorage; the new page applies and posts them.
try {
  const left = JSON.parse(sessionStorage.getItem('rd-view-pending') || 'null');
  sessionStorage.removeItem('rd-view-pending');
  if (left && left.project === project && left.keys) {
    data = { ...data, ...left.keys };
    for (const k of Object.keys(data)) if (data[k] === null) delete data[k];
    post(project, left.keys, false);
  }
} catch (e) { /* storage blocked: the beacon alone */ }

export function flushView(beacon) {
  clearTimeout(timer); timer = 0;
  if (!Object.keys(pending).length || !project) return;
  if (beacon) { try { sessionStorage.setItem('rd-view-pending', JSON.stringify({ project, keys: pending })); } catch (e) { /* blocked */ } }
  const body = pending; pending = {};
  post(project, body, beacon);
}

// the user's state for a project the page did not open with (the boot has the first one's)
export async function useProject(id, fetchState) {
  flushView(false);
  project = id;
  if (BOOT && BOOT.project === id && BOOT.view && !useProject.left) { useProject.left = true; return data; }
  useProject.left = true;
  data = (await fetchState(id)) || {};
  if (!Object.keys(data).length) migrate(id);
  return data;
}

export function viewGet(key) { return data[key]; }

// set keys (null removes one). Continuous values (scroll, cursor) are posted after 400 ms of quiet and flushed on pagehide;
// opts.now (every discrete change: layout, toggle, tab, theme, font, level, file) posts at once, with the pending keys, keepalive
export function viewSet(keys, opts) {
  for (const [k, v] of Object.entries(keys)) {
    if (JSON.stringify(v ?? null) === JSON.stringify(data[k] ?? null)) continue;   // the server has it: nothing to post
    const copy = v === undefined ? null : JSON.parse(JSON.stringify(v));   // a copy: the caller goes on changing its object
    if (copy === null) delete data[k]; else data[k] = copy;
    pending[k] = copy;
  }
  if (opts && opts.now) { flushView(false); return; }
  if (!timer && Object.keys(pending).length) timer = setTimeout(() => flushView(false), DELAY);
}

// one toggle of `toggles` (comments, diffBars, ...): the others stay
export function viewToggle(name, on) {
  viewSet({ toggles: { ...(data.toggles || {}), [name]: on } }, { now: true });
}
export function toggleOf(name, def) {
  const t = data.toggles;
  return t && typeof t[name] === 'boolean' ? t[name] : def;
}

window.addEventListener('pagehide', () => flushView(true));
// theme.js is a classic script in <head>: it reaches the helper through this
window.rdView = { set: viewSet };
