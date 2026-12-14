// Review desk: the page. Plain ES modules: the server bundles them with esbuild when it is
// installed (reviewdesk/assets.py) and serves them one by one when it is not. The comments
// list and a thread's detail are rendered by the server (reviewdesk/render.py) and swapped in
// by htmx; this code draws the rest (see "the comments pane" below).
import { CiteHover } from './citehover.js';
import { SyncIndex, LabelIndex } from './sync.js';
import { PdfView } from './pdfview.js';
import { Layout } from './layout.js';
import { h, sendOnCtrlEnter } from './dom.js';
import { hitlPane } from './hitlpane.js';
import { DiffDesk } from './diff.js';         // diff gutter
import { StatusMarks } from './statusmarks.js';   // status marks
import { statusMenu } from './statusmarks.js';   // status edit
import { SelComment, SPARKLES } from './selcomment.js';   // selection comment; the sparkles of a Claude chat
import { Grounding } from './grounding.js';   // grounding
import { CommentMarks } from './commentmarks.js';   // comment highlights
import { findBar } from './findbar.js';   // editor search box

const $ = (id) => document.getElementById(id);
const CM = window.CodeMirror;

// The page's timings in ms: the live poll (every `poll`; the comments every 5th poll while no
// @claude request is pending), the build poll while a build runs, and the hover delay of the
// popovers (null: each module's own). URL parameters ?poll=, ?buildPoll= and ?hover= set them
// (the browser tests, tests/e2e/run.mjs); without them the page runs at these defaults.
const TIMING = (() => {
  const q = new URLSearchParams(location.search);
  const ms = (name, fallback) => { const v = Number(q.get(name)); return q.has(name) && v > 0 ? v : fallback; };
  return { poll: ms('poll', 4000), buildPoll: ms('buildPoll', 1500), hover: ms('hover', null) };
})();
let polls = 0;   // live polls done (pollLive and the comments' refresh, when due, both settled)

// the status icons (stale PDF in the PDF bar; clean build, full compile in the header): one 24-unit viewBox at 14 px, stroked in currentColor
const statusSvg = (d) => '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false"><path fill="none" ' +
  `stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="${d}"/></svg>`;
const WARNING = statusSvg('M12 3 2 21h20zM12 10v5M12 18v.01');
const INFO = statusSvg('M12 2a10 10 0 1 0 0 20 10 10 0 1 0 0-20zM12 11v6M12 7v.01');
const HOURGLASS = statusSvg('M6 3h12M6 21h12M8 3v2l4 7-4 7v2M16 3v2l-4 7 4 7v2');
const SYNCING = statusSvg('M21 12a9 9 0 0 1-15.5 6.2M3 12a9 9 0 0 1 15.5-6.2M18.5 2v4h-4M5.5 22v-4h4');
const TICK = statusSvg('M4 12.5 9.5 18 20 6');

// ---- small helpers ---------------------------------------------------------

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, body) {
  const options = { credentials: 'same-origin' };
  if (body !== undefined) {
    options.method = 'POST';
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  let data = null;
  try { data = await response.json(); } catch (e) { /* not JSON */ }
  if (response.status === 401 && path !== '/api/session') showLogin();
  // a comment, message or angle deleted elsewhere (store.Gone): the comments and angles as they are now
  if (response.status === 409 && data && data.gone) refreshReview(true).catch(() => {});
  if (!response.ok) throw new ApiError(response.status, (data && data.error) || response.statusText);
  return data;
}

// The message line. -> the message's number, for unsay
function say(text, isError) {
  const el = $('message');
  el.textContent = text || '';
  el.classList.toggle('error', !!isError);
  clearTimeout(say.timer);
  if (text && !isError) say.timer = setTimeout(() => { el.textContent = ''; }, 5000);
  say.n = (say.n || 0) + 1;
  return say.n;
}

// Clear message `n` (say's number) if it is still the one shown: a message said since stays
function unsay(n) {
  if (say.n === n) say('');
}

function when(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return iso || '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ---- state -----------------------------------------------------------------
const S = {
  user: null, project: null, manifest: null, repo: null,
  plan: { roots: [], nodes: {} }, hitl: { sections: [], items: [] },
  sync: new SyncIndex({ files: [], pages: [] }),
  labels: new LabelIndex(null),     // the \label commands' exact places (sync.js)
  threads: [], angles: {},
  planCheck: null,                   // plan markers: the paragraph changes on disk now (refreshPlanCheck)
  sideTab: 'hitl',                   // the tab of the side panel
  selected: null,                    // {kind: plan|hitl|thread|source|pdf, ...}
  collapsed: new Set(), docs: new Map(), current: null, files: new Set(),
  defaultModel: null, models: [],    // settings: the reviewer's default model (server-side) and the project's model names
  engine: null, engines: [],         // settings: the project's LaTeX engine (null: no build) and the choices
};
let cm = null;
let pdf = null;
let layout = null;

// ---- login -----------------------------------------------------------------
function showLogin() {
  $('login').hidden = false;
  $('login-name').focus();
}

$('login-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  $('login-error').textContent = '';
  try {
    const data = await api('/api/session', { name: $('login-name').value });
    S.user = data.user;
    $('login').hidden = true;
    // logged in again after the session ended: keep the open project and its unsaved edits
    if (S.project) { $('user-name').textContent = S.user.name; await refreshReview(true); } else await start();
  } catch (e) {
    $('login-error').textContent = e.message;
  }
});

$('logout').addEventListener('click', async () => {
  if (dirtyFiles().length && !confirm('There are unsaved edits. Log out anyway?')) return;
  await api('/api/session', { logout: true });
  S.docs.clear();
  location.reload();
});

// ---- editor ----------------------------------------------------------------
const EDITOR_FONT = { def: 12.5, min: 8, max: 32, step: 1 };   // px: the editor's text size under Ctrl+wheel
let remeasure = () => {};   // cm.refresh() keeping the line at the top of the view (makeEditor)
let whenShown = (fn) => fn();   // fn() scrolls the editor: now, or once a hidden editor is shown (makeEditor)
const toggleLineComment = (ed) => ed.isReadOnly() ? CM.Pass : ed.toggleComment();
function makeEditor() {
  cm = CM($('editor'), {
    mode: 'stex', lineNumbers: true, lineWrapping: true, styleActiveLine: true,
    gutters: ['CodeMirror-linenumbers'], readOnly: true,
    extraKeys: {
      'Ctrl-S': save, 'Cmd-S': save,
      // stock commands: toggleComment (addon/comment) uses the stex lineComment '%';
      // swapLineUp/Down (keymap/sublime) return Pass on a read-only editor
      'Ctrl-/': toggleLineComment, 'Cmd-/': toggleLineComment,
      'Alt-Up': 'swapLineUp', 'Alt-Down': 'swapLineDown',
    },
  });
  const wrap = cm.getWrapperElement();
  // The line at the top of the view stays there when the editor's size or text size changes.
  // With lineWrapping a new width changes the heights of the wrapped lines, and the same
  // scrollTop in pixels would show another line. Every size change of the editor (a pane shown
  // or hidden, a divider dragged, the window resized, the editor itself shown) reaches the
  // ResizeObserver below: cm.refresh() remeasures the lines, then the view goes back to the
  // line and the same fraction of its height, as recorded at the last scroll or edit at the
  // old size. A scroll made in the meantime by other code (opening a file at a line while the
  // editor was hidden, another file swapped in) is kept: no place is put back then. A
  // scroll asked for while the editor is hidden (whenShown) runs once it is shown and measured.
  let place = null, size = null;
  const sizeNow = () => ({ w: wrap.clientWidth, h: wrap.clientHeight });
  const topPlace = () => {
    const top = cm.getScrollInfo().top, line = cm.lineAtHeight(top, 'local');
    return { doc: cm.getDoc(), at: cm.getDoc().scrollTop, line,
             frac: (top - cm.heightAtLine(line, 'local')) / (cm.getLineHandle(line).height || 1) };
  };
  const putTop = (p) => {   // up to three tries: each scroll measures the lines it brings into view
    for (let k = 0; k < 3; k++) {
      const y = cm.heightAtLine(p.line, 'local') + p.frac * (cm.getLineHandle(p.line).height || 0);
      if (Math.abs(cm.getScrollInfo().top - y) < 1) break;
      cm.scrollTo(null, y);
    }
  };
  const keepTop = (change) => {   // change() resizes the lines; cm.refresh() remeasures them
    const p = place && place.doc === cm.getDoc() && (place.run || place.line < cm.lineCount()) ? place : null;
    if (change) change();
    cm.refresh();
    if (!wrap.clientWidth) return;   // hidden: no view to keep; the observer puts it back when shown
    if (p && p.run) p.run(); else if (p) putTop(p);
    place = topPlace();
  };
  remeasure = () => keepTop();
  whenShown = (fn) => { if (wrap.clientWidth) fn(); else place = { doc: cm.getDoc(), run: fn }; };
  const record = () => {   // a scroll or an edit at the size the place was taken at
    const s = sizeNow();
    if (size && s.w === size.w && s.h === size.h) place = topPlace();
  };
  cm.on('scroll', record);
  cm.on('changes', record);
  new ResizeObserver(() => {
    const s = sizeNow();
    if (!s.w || !s.h) { size = null; return; }   // hidden: remeasured when shown, also at the same size
    if (size && s.w === size.w && s.h === size.h) return;
    const sc = cm.getScrollInfo(), at = cm.getDoc().scrollTop;
    // put back unless other code scrolled meanwhile; a scroll to the new end is the browser's clamp
    if (place && !place.run && place.at !== at && at < sc.height - sc.clientHeight - 1) place = null;
    size = s;
    keepTop();
  }).observe(wrap);
  // Ctrl+wheel over the editor sets its text size (the CSS variable --rd-editor-font), not
  // the page's zoom; kept per viewer in localStorage. cm.refresh() remeasures the lines, so
  // marks, icons, gutters and popovers follow the new size.
  let fontPx = EDITOR_FONT.def;
  const setFont = (px) => {
    if (wrap.clientWidth) place = topPlace();
    keepTop(() => wrap.style.setProperty('--rd-editor-font', px + 'px'));
    fontPx = px;
  };
  try { fontPx = Number(localStorage.getItem('rd-editor-font')) || EDITOR_FONT.def; } catch (e) { /* private mode */ }
  const saved = Math.min(EDITOR_FONT.max, Math.max(EDITOR_FONT.min, fontPx));
  fontPx = EDITOR_FONT.def;
  if (saved !== EDITOR_FONT.def) setFont(saved);
  // capture phase on the wrapper: CodeMirror's own wheel handler (on its scroller, inside)
  // never sees a Ctrl+wheel, so the text does not scroll while it grows
  wrap.addEventListener('wheel', (ev) => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault(); ev.stopPropagation();
    if (!ev.deltaY) return;
    const next = Math.min(EDITOR_FONT.max, Math.max(EDITOR_FONT.min, fontPx + (ev.deltaY < 0 ? EDITOR_FONT.step : -EDITOR_FONT.step)));
    if (next === fontPx) return;
    setFont(next);
    try { localStorage.setItem('rd-editor-font', String(fontPx)); } catch (e) { /* private mode */ }
  }, { passive: false, capture: true });
  cm.addKeyMap(findBar(cm));   // search box: Ctrl+F, Enter next, Shift+Enter previous, Esc closes
  cm.on('change', () => {
    const cur = S.current && S.docs.get(S.current);
    if (cur) { cur.dirty = cur.doc.getValue() !== cur.saved; updateFileState(); }
  });
  // A plain click on a line scrolls the PDF to it (forward search). The DOM click
  // comes after CodeMirror has placed the cursor, also when the click fell inside
  // an existing selection.
  cm.getWrapperElement().addEventListener('click', (ev) => {
    if (ev.button !== 0 || ev.shiftKey || ev.target.closest('.CodeMirror-gutters, .CodeMirror-dialog')) return;
    setTimeout(() => {
      if (cm.somethingSelected() || !S.current) return;
      forward(S.current, cm.getCursor().line + 1, { quiet: true, stay: true });
    }, 0);
  });
}

function dirtyFiles() {
  return [...S.docs.entries()].filter(([, d]) => d.dirty).map(([name]) => name);
}

// Each line remembers which line of the published file it is (the server's exact line
// map: 0 for a line new or changed since the build), so that forward and inverse search
// keep working while the text is edited; a line typed here has none.
function setPubLines(doc, lineMap) {
  let n = 0;
  doc.eachLine((handle) => { n++; handle.pubLine = lineMap ? lineMap[n] || 0 : n; });
}

// Replace the text of `doc` by `text`, changing only the span between their common start
// and end: the cursor, marks, icons and undo history outside it stay where they are.
function replaceText(doc, text) {
  const old = doc.getValue();
  if (old === text) return;
  let a = 0;
  while (a < old.length && a < text.length && old[a] === text[a]) a++;
  let b = 0;
  while (b < old.length - a && b < text.length - a && old[old.length - 1 - b] === text[text.length - 1 - b]) b++;
  doc.replaceRange(text.slice(a, text.length - b), doc.posFromIndex(a), doc.posFromIndex(old.length - b), '+disk');
}

// The exact edits since the text last saved or loaded (entry.saved), for the save: entry.steps is
// one [[offset, deleted, inserted]] per CodeMirror change, each on the text the one before made
// (UTF-16 offsets; the server converts and checks them). entry.shadow is the text after the last change.
function trackChanges(entry) {
  entry.doc.on('change', (doc, ch) => {
    const text = entry.shadow;
    let off = 0;
    for (let l = 0; l < ch.from.line; l++) off = text.indexOf('\n', off) + 1;
    off += ch.from.ch;
    const deleted = ch.removed.join('\n').length, inserted = ch.text.join('\n');
    entry.steps.push([[off, deleted, inserted]]);
    entry.shadow = text.slice(0, off) + inserted + text.slice(off + deleted);
  });
  rebase(entry);
}
// The editor's text is not a sequence of recorded edits of entry.saved (it was just replaced as a
// whole): the one edit that replaces all of it.
function rebase(entry) {
  const text = entry.doc.getValue();
  entry.shadow = text;
  entry.steps = text === entry.saved ? [] : [[[0, entry.saved.length, text]]];
}

// A paragraph changed both on disk and in the editor (the server's merge by paragraph): the
// editor keeps its own text there, unsaved, with an amber background on its lines; the disk
// keeps the other text until the next save writes the editor's. The marks go at that save.
function conflictLines(conflicts) {
  return conflicts.map((c) => c.end > c.start ? `lines ${c.start}-${c.end}` : `line ${c.start}`).join(', ');
}
function markConflicts(entry, path, conflicts) {
  for (const h of entry.conflictMarks || []) entry.doc.removeLineClass(h, 'background', 'rd-conflict');
  entry.conflictMarks = [];
  for (const c of conflicts || []) {
    for (let n = c.start; n <= Math.max(c.start, c.end) && n <= entry.doc.lineCount(); n++) {
      entry.conflictMarks.push(entry.doc.addLineClass(n - 1, 'background', 'rd-conflict'));
    }
  }
  if (conflicts && conflicts.length) {
    say(`${path}: ${conflictLines(conflicts)} also changed on disk. Your text there is kept in the editor, unsaved (amber); the rest is merged. Ctrl+S saves your text over the disk's.`, true);
  }
}

// The file changed on disk (an agent, another editor; /live tells): the editor shows
// the disk's text, never a second, older version. Unsaved edits are kept: they are merged
// into the disk's text by paragraph (the server's merge) and the editor shows the result,
// still unsaved, its base now the disk's version. A paragraph changed on both sides keeps
// the editor's text, marked (markConflicts); the next save writes it.
async function syncFromDisk(path, diskSha) {
  const entry = S.docs.get(path);
  if (!entry || !diskSha || diskSha === entry.sha || entry.saving) return;   // saving: the desk's own write
  if (entry.dirty) {
    const mine = entry.doc.getValue();
    const out = await api(`/api/p/${S.project}/file`, { path, text: mine, base: entry.saved, merge: true });
    if (S.docs.get(path) !== entry || entry.saving || entry.doc.getValue() !== mine) return;   // typed meanwhile: the next poll merges
    entry.sha = out.sha; entry.saved = out.disk;
    replaceText(entry.doc, out.text);
    rebase(entry);
    markConflicts(entry, path, out.conflicts);
    entry.dirty = entry.doc.getValue() !== entry.saved;
    if (S.current === path) { drawCommentMarks(); if (statusMarks) statusMarks.drawGutter(); updateFileState(); }
    if (diffDesk) diffDesk.update();
    return;
  }
  const data = await api(`/api/p/${S.project}/file?path=${encodeURIComponent(path)}`);
  if (S.docs.get(path) !== entry || entry.dirty || data.sha === entry.sha) return;   // edited or reloaded meanwhile
  const current = S.current === path, doc = entry.doc;
  const cursor = doc.getCursor(), scroll = current && cm.getScrollInfo();
  entry.sha = data.sha; entry.saved = data.text;
  doc.setValue(data.text);
  setPubLines(doc, data.line_map);
  doc.clearHistory();                       // no undo back to the old text
  rebase(entry);
  doc.setCursor(cursor, null, { scroll: false });
  entry.dirty = false;
  refreshPlanCheck();                       // plan markers: a load of the disk's text
  if (current) {
    cm.scrollTo(scroll.left, scroll.top);
    drawCommentMarks();
    if (statusMarks) statusMarks.drawGutter();
    updateFileState();
  }
  if (diffDesk) diffDesk.update();   // diff gutter
  refreshReview().catch(() => {});   // the comments' places in the new text (the server maps them; a comment whose text was deleted is gone)
}

// Open a file in the editor, optionally at lines: at.line (and at.end) are lines of
// the editor's text; at.pub (and at.pubEnd) are lines of the published file
// (SyncTeX, plan, hitl), converted once the file is loaded.
// Returns the editor line placed at, true when opened without one, false on failure.
async function openFile(path, at = {}) {
  if (!S.files.has(path)) { say(`${path} is not among the project's source files`, true); return false; }
  // Opening a file shows the editor; at.keep (going to a plan, hitl or comment item)
  // loads it without changing the layout, so a hidden editor stays hidden.
  if (layout && !placing && !at.keep) layout.show('editor');
  let entry = S.docs.get(path);
  if (!entry) {
    const data = await api(`/api/p/${S.project}/file?path=${encodeURIComponent(path)}`);
    const doc = CM.Doc(data.text, 'stex');
    entry = { doc, sha: data.sha, saved: data.text, dirty: false };
    trackChanges(entry);
    setPubLines(doc, data.line_map);
    doc.clearHistory();
    S.docs.set(path, entry);
    refreshPlanCheck();               // plan markers: every file load
  }
  if (S.current !== path) {
    S.current = path;
    cm.swapDoc(entry.doc);
    cm.setOption('readOnly', false);
    $('file').textContent = path;
    drawCommentMarks();
    markFile();
  }
  updateFileState();
  let line = at.line, endLine = at.end;
  if (at.pub) {
    line = curLineOf(path, at.pub);
    endLine = at.pubEnd && curLineOf(path, at.pubEnd);
    if (!line) say(`Line ${at.pub} of ${path} in the last build is not in the file as it is now (changed since): no line to go to`);
  }
  remeasure();   // measured at the editor's size now (just shown, say) before placing the line
  if (line) {
    const from = Math.max(0, Math.min(line - 1, cm.lineCount() - 1));
    const to = Math.max(from, Math.min((endLine || line) - 1, cm.lineCount() - 1));
    const whole = at.whole || (endLine && endLine > line);      // at.whole: select the lines, also a single one
    cm.setSelection({ line: from, ch: 0 }, { line: to, ch: whole ? cm.getLine(to).length : 0 }, { scroll: false });
    // again once the lines scrolled to are measured (wrapped lines off screen have estimated heights)
    whenShown(() => {
      for (let k = 0; k < 3; k++) {
        const y = Math.max(0, cm.charCoords({ line: from, ch: 0 }, 'local').top - cm.getScrollInfo().clientHeight / 3);
        if (Math.abs(cm.getScrollInfo().top - y) < 1) break;
        cm.scrollTo(null, y);
      }
    });
    flashLine(from);
  }
  return line || true;
}

// Open a file at a line of the published file and forward-search it in the PDF
// (opts.forward false: open only). True when the PDF has a place for it.
async function goSource(path, pubLine, opts = {}) {
  const line = await openFile(path, { pub: pubLine, keep: opts.keep });
  return typeof line === 'number' && opts.forward !== false && forward(path, line, opts);
}

// no file open: an empty, read-only editor
function clearEditor() {
  S.current = null;
  cm.swapDoc(CM.Doc('', 'stex'));
  cm.setOption('readOnly', true);
  $('file').textContent = '';
}

function flashLine(line) {
  const handle = cm.getLineHandle(line);
  if (!handle) return;
  cm.addLineClass(handle, 'background', 'rd-flash');
  setTimeout(() => cm.removeLineClass(handle, 'background', 'rd-flash'), 1600);
}

// current editor line (1-based) -> line of the published file, or null when that line
// is not in the last build (new or changed since): no nearby line stands in for it.
// A file not open in the editor is the built one unless it changed on disk since.
function pubLineOf(path, line) {
  const entry = S.docs.get(path);
  if (!entry) return S.repo && (S.repo.changed || []).includes(path) ? null : line;
  const handle = entry.doc.getLineHandle(line - 1);
  return (handle && handle.pubLine) || null;
}

// line of the published file -> current editor line (1-based), or null when it is not
// in the file as it is now
function curLineOf(path, pubLine) {
  const entry = S.docs.get(path);
  if (!entry) return S.repo && (S.repo.changed || []).includes(path) ? null : pubLine;
  let found = null, n = 0;
  entry.doc.eachLine((handle) => {
    n++;
    if (found === null && handle.pubLine === pubLine) found = n;
  });
  return found;
}

// the SyncTeX boxes of exactly line `pubLine` of the published file (none when it typeset nothing)
function lineRects(path, pubLine) {
  return pubLine ? S.sync.forward(path, pubLine) : [];
}

// The exact place of line `pubLine` of the published file: its SyncTeX boxes; for a line
// that typeset nothing but holds a \label, that label's place from the build (labels.json:
// the label `key` when given, else the line's first). -> {rects, label}: rects [] when it
// has no place; label the line's label entry when it was asked.
function placeOf(path, pubLine, key) {
  const rects = lineRects(path, pubLine);
  if (rects.length || !pubLine) return { rects, label: null };
  const label = S.labels.at(path, pubLine, key);
  const at = LabelIndex.rect(label);
  return { rects: at ? [at] : [], label };
}

function updateFileState() {
  const entry = S.current && S.docs.get(S.current);
  let text = '';
  if (entry && entry.dirty) text = 'unsaved changes (Ctrl+S saves)';
  $('file-state').textContent = text;
  $('file-state').classList.toggle('warn-text', !!text);
}

function updateStale() {
  const el = $('stale');
  const changed = (S.repo && S.repo.changed) || [];
  el.hidden = !changed.length;
  if (changed.length) {
    const msg = `PDF is older than the source: ${changed.length} file${changed.length > 1 ? 's' : ''} edited since the build`;
    el.innerHTML = WARNING;
    el.setAttribute('aria-label', msg);
    el.title = `${msg}\n${changed.join('\n')}`;
  }
  updateFileState();
}

// Save (Ctrl+S / Cmd+S in the editor; there is no button): the text goes into the project's working tree on disk (no commit, no branch);
// when the file changed on disk since it was loaded, the edits are merged into it by paragraph
// (the editor then shows the merged text). A paragraph changed on both sides keeps the disk's
// text on disk and the editor's in the editor, unsaved and marked; everything else is written.
async function save() {
  const path = S.current, entry = path && S.docs.get(path);
  if (!entry || !entry.dirty) { if (entry) say('No unsaved changes'); return; }
  const text = entry.doc.getValue();
  entry.saving = true;
  try {
    const sent = entry.steps.length;
    const out = await api(`/api/p/${S.project}/file`, { path, text, base_sha: entry.sha, base: entry.saved, steps: entry.steps });
    const conflicts = out.conflicts || [], editor = conflicts.length ? out.editor : out.text;
    // based: the editor's text is now an edit of the text written. Else it still is an edit of
    // the old base, which is kept, and the next /live poll merges it onto the disk (syncFromDisk)
    let based = true;
    markConflicts(entry, path, []);
    if (editor !== text) {   // merged with a change on disk: the editor shows it, with what was typed since the save began
      const now = entry.doc.getValue();
      if (now === text) replaceText(entry.doc, editor);
      else if (conflicts.length) based = false;
      else {
        const shown = await api(`/api/p/${S.project}/file`, { path, text: now, base: text, merge: true });
        if (entry.doc.getValue() === now && !(shown.conflicts || []).length) replaceText(entry.doc, shown.text);
        else based = false;
      }
    }
    if (based) {
      entry.sha = out.sha; entry.saved = out.text;
      if (out.text === text) entry.steps = entry.steps.slice(sent);   // typed since: still exact edits of the text saved
      else rebase(entry);
    }
    entry.dirty = entry.doc.getValue() !== entry.saved; entry.saving = false;
    S.repo = out.repo;
    if (diffDesk) diffDesk.update();   // diff gutter
    updateStale();
    if (groundingMarks) groundingMarks.load(S.project).catch((e) => say(e.message, true));   // the saved text's places now, not at the next poll
    say(out.changed ? `Saved ${path} to the working tree (not committed)` : 'Nothing changed');
    if (based) markConflicts(entry, path, conflicts);   // after the line above: its notice stays
    refreshPlanCheck();               // plan markers: every save
    await refreshReview();
  } catch (e) {
    entry.saving = false;
    say(e.status === 409 ? `${e.message}. Copy your text, reload the page, and apply it again.`
      : `Save failed: ${e.message}`, true);
  }
}

// the source comments of the open file: a light blue highlight on their text (commentmarks.js)
function drawCommentMarks() {
  if (commentMarks) commentMarks.draw();
}

// ---- linking source and PDF ---------------------------------------------------
// opts.quiet: no message, and scroll only when the place is off screen;
// opts.stay: do not reopen a hidden PDF pane (a plain click in the source).
// opts.label: the \label key to go to when the line typesets nothing (a plan node's label).
function forward(path, curLine, opts = {}) {
  const pub = pubLineOf(path, curLine);
  const { rects, label } = placeOf(path, pub, opts.label);
  if (!rects.length) {
    // a line not in the last build: said also on a plain click (quiet), where the user acts
    if (!pub) say(`${path}:${curLine} is not in the last build (new or changed since): compile to see it in the PDF`);
    else if (label) say(`No PDF position for ${path}:${curLine}: its \\label{${label.key}} has no exact place in the PDF (${label.why})`);
    else if (!opts.quiet) say(`No PDF position for ${path}:${curLine} (the line typesets nothing)`);
    return false;
  }
  pdf.highlight(rects);
  if (opts.stay && !layout.isShown('pdf')) return true;
  layout.show('pdf');
  pdf.scrollTo(rects[0].page, rects[0].y, opts.quiet);
  return true;
}

// The exact places (placeOf) of editor lines from..to (1-based) of `path`: those of every
// line of the range that is in the last build and has one (none when no line has).
function rangeRects(path, from, to) {
  const pubs = [];
  for (let line = from; line <= to; line++) pubs.push(pubLineOf(path, line));
  return pubRects(path, pubs);
}

// the exact places of lines `pubs` of the published file, in reading order; a line with none adds nothing
function pubRects(path, pubs) {
  const seen = new Set(), rects = [];
  for (const pub of pubs) {
    for (const r of placeOf(path, pub).rects) {
      const key = [r.page, r.x, r.y, r.w].join();
      if (seen.has(key)) continue;
      seen.add(key); rects.push(r);
    }
  }
  return rects.sort((a, b) => a.page - b.page || a.y - b.y || a.x - b.x);
}

// Lines line..end of the file as it is on disk now (a plan node's live place, an
// unplanned paragraph: refreshPlanCheck), selected in the editor, and in the PDF the
// exact places of exactly those lines that are in the last build. go.stay (selecting an
// item, a plan paragraph row): a hidden PDF stays hidden.
async function goLines(file, line, end, go = {}) {
  const entry = S.docs.get(file);
  if (entry && entry.dirty) say(`${file} has unsaved edits: the lines shown are those of the file on disk`);
  await openFile(file, { line, end, keep: true, whole: true });
  const rects = rangeRects(file, line, end);
  if (!rects.length) {
    pdf.highlight([]);
    say(`No PDF position for ${file}:${line}-${end}: no line of it has a typeset box in the last build (new since the build, or it typesets nothing)`);
    return;
  }
  pdf.highlight(rects);
  if (go.stay && !layout.isShown('pdf')) return;
  layout.show('pdf');
  pdf.scrollTo(rects[0].page, rects[0].y);
}

// Open lines pubFirst..pubLast of the published file, selected, and highlight all
// their rects in the PDF, scrolled to the first. When no line of the range has a box,
// the item's stated page (if any): no other line stands in. go.stay (selecting a
// comment): a hidden PDF stays hidden.
async function goRange(path, pubFirst, pubLast, page, go = {}) {
  const from = await openFile(path, { pub: pubFirst, pubEnd: pubLast, keep: true, whole: true });
  if (typeof from !== 'number') { if (page) showPage(page, 0, go); return; }
  const rects = rangeRects(path, from, Math.max(from, curLineOf(path, pubLast) || from));
  if (rects.length) {
    pdf.highlight(rects);
    if (go.stay && !layout.isShown('pdf')) return;
    layout.show('pdf');
    pdf.scrollTo(rects[0].page, rects[0].y);
  } else if (page) {
    showPage(page, 0, go);
  }
}

// Go to a PDF page (and y), reopening the PDF pane if it is hidden; go.stay (selecting a
// comment): a hidden PDF stays hidden; go.quiet: scroll only when the place is off screen.
function showPage(page, y, go = {}) {
  if (go.stay && !layout.isShown('pdf')) return;
  layout.show('pdf');
  pdf.highlight([]);
  pdf.scrollTo(page, y, go.quiet);
}

async function inverse(where) {
  // only a point inside a typeset box has a source place: no nearest box stands in (the server's lookup)
  const { hit } = await api(`/api/p/${S.project}/synctex/inverse?page=${where.page}&x=${where.x}&y=${where.y}`);
  if (!hit) {
    say(S.manifest && S.manifest.synctex.available ? 'No source place here: no typeset source line holds this point'
      : 'No source place here (the bundle has no SyncTeX data)');
    return;
  }
  if (!S.files.has(hit.file)) { say(`This spot comes from ${hit.file}, which is not an editable source`); return; }
  await goSource(hit.file, hit.line, { forward: false });
}

// ---- navigator -------------------------------------------------------------
const STATUS_MARK = { done: '✓', live: '●', trial: '◐', stale: '✗', draft: '○', backlog: '◇', redo: '↻' };

// the threads whose anchor has all the fields of `anchor`, e.g. {type: 'plan', node}; not
// one's drafts (their composer shows them: myDraft)
function threadsOn(anchor) {
  return S.threads.filter((t) => t.status !== 'draft' && Object.entries(anchor).every(([k, v]) => t.anchor[k] === v));
}

// a thread shown in the lists, the gutter and the pins: open (or one's draft), or all with "open only" off
function listed(t) { return t.status === 'open' || t.status === 'draft' || !$('open-only').checked; }

function openCount(list) { return list.filter((t) => t.status === 'open').length; }
function commentChip(list) {
  const n = openCount(list);
  return n ? h('span', { class: 'chip note', title: 'Open comments' }, n) : null;
}
const isSelected = (sel) => !!S.selected && ['kind', 'id'].every((k) => S.selected[k] === sel[k]);

// The plan pane (the plan tree) and the side panel (items to decide and comments).
function drawList() {
  for (const b of document.querySelectorAll('.tabs button[data-tab]')) {
    const on = b.dataset.tab === 'plan' || b.dataset.tab === S.sideTab;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
  }
  $('open-only-wrap').hidden = S.sideTab !== 'comments';
  $('settled-wrap').hidden = S.sideTab !== 'hitl';
  const draw = (list, filterBox, fn) => {
    const scroll = list.scrollTop;
    list.textContent = '';
    fn(list, filterBox.value.trim().toLowerCase());
    list.scrollTop = scroll;
  };
  draw($('list'), $('filter'), drawPlan);
  // the comments list is the server's (render.py, swapped in by htmx): only shown or hidden here
  $('side-list').hidden = S.sideTab !== 'hitl';
  $('comments-pane').hidden = S.sideTab !== 'comments';
  if (S.sideTab === 'hitl') draw($('side-list'), $('side-filter'), hitl.drawList);
  $('count-plan').textContent = Object.keys(S.plan.nodes).length || '';
  $('count-hitl').textContent = hitl.openCount() || '';
  $('count-comments').textContent = openCount(S.threads) || '';
}

// The plan tree: the nodes that match the filter and their ancestors, indented by
// depth and foldable (the folds are kept per project). False when the filter leaves none of it.
// t: {nodes, roots, kind, cls, head, text(n), cells(n), key(id), unit(id), anchor(id),
//     extra(id, depth): rows shown after the node's children, kids(n): the children in the order shown (optional)}
function drawTree(list, filter, t) {
  const keep = new Set();
  if (filter) {
    for (const n of Object.values(t.nodes)) {
      if (!t.text(n).toLowerCase().includes(filter)) continue;
      for (let cur = n; cur; cur = t.nodes[cur.parent]) keep.add(cur.id);
    }
    if (!keep.size) return false;
  }
  if (t.head) list.append(t.head);
  const walk = (id, depth) => {
    const n = t.nodes[id];
    if (!n || (filter && !keep.has(id))) return;
    const key = t.key(id), kids = t.kids ? t.kids(n) : n.children || [];
    const sel = { kind: t.kind, id };
    const closed = !filter && S.collapsed.has(key);
    list.append(h('div', {
      class: `row ${t.cls}` + (isSelected(sel) ? ' selected' : ''),
      style: `padding-left:${6 + depth * 14}px`, dataset: { id }, title: key,
      onclick: () => select(sel),
    },
      h('span', { class: 'twist' + (kids.length ? '' : ' none'), onclick: (ev) => { ev.stopPropagation(); toggleFold(key); } },
        kids.length ? (closed ? '▸' : '▾') : ''),
      t.cells(n), anglesChip(t.unit(id)), commentChip(threadsOn(t.anchor(id)))));
    if (!closed) for (const kid of kids) walk(kid, depth + 1);
    if (!closed && t.extra) list.append(...t.extra(id, depth + 1));
  };
  for (const root of t.roots) walk(root, 0);
  return true;
}

function toggleFold(key) {
  if (S.collapsed.has(key)) S.collapsed.delete(key); else S.collapsed.add(key);
  try { localStorage.setItem('rd-collapsed-' + S.project, JSON.stringify([...S.collapsed])); } catch (e) { /* private mode */ }
  drawList();
}

function drawPlan(list, filter) {
  const check = S.planCheck || EMPTY_CHECK;
  const match = (u) => !filter || (u.words + ' ' + u.file).toLowerCase().includes(filter);
  // plan markers: unplanned paragraphs with no node to go under, markers naming no node
  const loose = check.unplanned.filter((u) => !(u.parent && S.plan.nodes[u.parent]) && match(u));
  const strays = check.conflicts.filter((c) => c.nodes.every((id) => !S.plan.nodes[id]));
  if (loose.length || strays.length) {
    list.append(h('div', { class: 'section-head' }, 'Paragraph changes outside the plan tree'));
    for (const u of loose) list.append(unplannedRow(u, 0));
    for (const c of strays) {
      list.append(h('div', { class: 'row para-row conflict-row', title: `${c.file}:${c.line}`,
        dataset: { file: c.file, line: c.line, marker: c.nodes[0] }, onclick: () => goLines(c.file, c.line, c.line, { stay: true }) },
        h('span', { class: 'twist none' }), h('span', { class: 'status st-stale' }, '!'),
        h('span', { class: 'row-main' }, h('span', { class: 'row-title' }, c.nodes.join(', ')),
          h('span', { class: 'row-note' }, `${c.reason} · ${c.file}:${c.line}` + (c.why ? ` · ${c.why}` : ''))),
        c.parent ? h('button', { type: 'button', class: 'create-node', title: `Create the plan node ${c.nodes[0]} under ${c.parent} (backlog)`,
          onclick: (ev) => { ev.stopPropagation(); createNode(c); } }, `Create node ${c.nodes[0]}`) : null));
    }
  }
  drawTree(list, filter, {
    nodes: S.plan.nodes, roots: S.plan.roots, kind: 'plan', cls: 'plan-row',
    text: (n) => n.title + ' ' + n.id + ' ' + n.note + ' ' + n.status + (goalOf(n) ? ' ' + goalText(goalOf(n).goal) + ' ' + (goalOf(n).goal.status || '') : ''),
    cells: (n) => [statusEditButton({ kind: 'plan', id: n.id },   // status edit
        h('span', { class: 'status st-' + (n.status || 'none'), title: n.status }, STATUS_MARK[n.status] || '?')),
      h('span', { class: 'row-main' }, h('span', { class: 'row-title' }, n.title),
        h('span', { class: 'row-note' }, n.note ? `${n.status} · ${n.note}` : n.status)), placeChip(n), goalChip(n)],
    key: (id) => id, unit: (id) => 'plan:' + id, anchor: (id) => ({ type: 'plan', node: id }),
    extra: (id, depth) => check.unplanned.filter((u) => u.parent === id && match(u)).map((u) => unplannedRow(u, depth)),
    kids: (n) => planKids(n, check),
  });
  if (!list.children.length) list.append(h('p', { class: 'muted pad' }, filter ? 'No plan node matches.' : 'This project has no plan tree.'));
}

// ---- plan markers: paragraph changes (planmarks.py) ---------------------------------
// A paragraph's plan node is placed by the line `% plan: <node id>` above it. On every
// file load and save the server checks the files on disk (GET plancheck): paragraphs
// with no marker (listed under the node whose section holds them, with "Add node"),
// nodes whose marker was removed ("Remove node"), and two nodes on one paragraph
// (shown, no fix), and markers naming no plan node ("Create node <id>", here and on the
// marker's gutter mark). Every node's place in the editor comes from this check: lines
// of the files on disk now (labels, headings, markers); the PDF keeps the build's. The
// /live poll's stamp of the source and plan files runs it again when they change.
// Nothing is written without a click.
const EMPTY_CHECK = { unplanned: [], conflicts: [], removed: [], files: [], nodes: {}, shas: {}, order: {} };
// one check at a time: calls while one runs make one more run after it (the promise of that run)
let planCheckRun = null, planCheckAgain = null;
function refreshPlanCheck() {
  if (!S.project) return Promise.resolve();
  if (planCheckRun) return (planCheckAgain = planCheckAgain || planCheckRun.then(() => { planCheckAgain = null; return refreshPlanCheck(); }));
  const project = S.project;
  planCheckRun = api(`/api/p/${project}/plancheck`).then((check) => {
    if (project !== S.project || JSON.stringify(check) === JSON.stringify(S.planCheck)) return;
    S.planCheck = check;
    drawList();
    if (S.selected && S.selected.kind === 'plan') drawDetail();
    if (statusMarks) statusMarks.update();   // the editor's plan marks: the places on disk now
  }).catch(() => {}).finally(() => { planCheckRun = null; });
  return planCheckRun;
}
// the plan read again (GET plan: the plan files on disk now), after the /live poll's plan stamp changed
function refreshPlan() {
  const project = S.project;
  return api(`/api/p/${project}/plan`).then((plan) => {
    if (project !== S.project || JSON.stringify(plan) === JSON.stringify(S.plan)) return;
    S.plan = plan;
    render(false);   // the plan pane, the detail panel and the status marks
  }).catch(() => {});
}
// a plan node's children as shown: paragraph nodes in their markers' order in the file on disk now (the
// check's order), the bundle's children not in it after them
function planKids(n, check) {
  const order = (check.order || {})[n.id];
  if (!order) return n.children || [];
  const kids = order.filter((k) => S.plan.nodes[k] && (n.children || []).includes(k));
  return kids.concat((n.children || []).filter((k) => !kids.includes(k)));
}
// a plan node's place: the check's (label, heading, marker or inherited: lines of the files on disk now, live)
// once the check is in, else the bundle's
function planPlace(n) {
  if (!n) return n;
  if (S.planCheck) { const live = S.planCheck.nodes[n.id]; return live ? { ...live, live: true } : null; }
  return n.source;
}
// a marker naming no plan node: "Create node <id>" (the check's parent; none: why not)
const strayMarkers = () => ((S.planCheck || EMPTY_CHECK).conflicts).filter((c) => c.reason === 'a marker naming no plan node');
// (only the plan file is written: a bare marker stays bare, the place of a paragraph not written yet)
async function createNode(c) {
  const id = c.nodes[0];
  const entry = S.docs.get(c.file);
  if (entry && entry.dirty) { say(`${c.file} has unsaved edits: save them first, then create the node`, true); return; }
  try {
    const r = await api(`/api/p/${S.project}/plannode`, { action: 'create', file: c.file, line: c.line, node: id });
    await afterPlanNode(r);
    say(`Created plan node ${id} under ${c.parent} (backlog), placed by its marker at ${c.file}:${c.line}` +
        (r.bundle ? '' : ' (the plan pane updates when the running build ends)'));
  } catch (e) {
    say(e.message, true);
    refreshPlanCheck();
  }
}
// a node with goal data: its writing-loop status
function goalChip(n) {
  if (n.goal && n.goal.error) return h('span', { class: 'chip warn', title: n.goal.error }, 'goal data unreadable');
  const g = goalOf(n);
  return g ? h('span', { class: 'chip goal-chip', title: 'Writing-loop status (its goal data)' }, g.goal.status || 'goal') : null;
}
function placeChip(n) {
  const src = planPlace(n);
  if (src && src.live && src.unwritten) return h('span', { class: 'chip', title: `Its marker at ${src.file}:${src.marker_line} is bare` }, 'not written yet');
  if (!src || !src.live || !(src.removed || src.conflict)) return null;
  return h('span', { class: 'chip warn', title: src.reason }, src.removed ? 'marker removed' : 'two nodes, one paragraph');
}
function unplannedRow(u, depth) {
  return h('div', { class: 'row para-row', style: `padding-left:${6 + depth * 14}px`, title: `${u.file}:${u.line}-${u.end_line}`,
    dataset: { file: u.file, line: u.line }, onclick: () => goLines(u.file, u.line, u.end_line, { stay: true }) },
    h('span', { class: 'twist none' }), h('span', { class: 'status st-none', title: 'Unplanned paragraph' }, '¶'),
    h('span', { class: 'row-main' }, h('span', { class: 'row-title' }, u.words + ' …'),
      h('span', { class: 'row-note' }, `Unplanned paragraph · ${u.file}:${u.line}` + (u.parent ? '' : ` · ${u.reason}`))),
    u.parent ? h('button', { type: 'button', class: 'add-node', title: `Add a plan node under ${u.parent} and its marker above the paragraph`,
      onclick: (ev) => { ev.stopPropagation(); addNode(u); } }, 'Add node') : null);
}
async function addNode(u) {
  const entry = S.docs.get(u.file);
  if (entry && entry.dirty) { say(`${u.file} has unsaved edits: save them first, then add the node`, true); return; }
  try {
    const r = await api(`/api/p/${S.project}/plannode`, { action: 'add', file: u.file, line: u.line, sha: S.planCheck.shas[u.file] });
    await afterPlanNode(r);
    say(`Added plan node ${r.node} and its marker above ${u.file}:${u.line}` + (r.bundle ? '' : ' (the plan pane updates when the running build ends)'));
  } catch (e) {
    say(e.message, true);
    refreshPlanCheck();
  }
}
async function removeNode(id) {
  if (!confirm(`Remove plan node ${id}? Its marker is gone from the source; its plan file (and its goal data) is deleted.`)) return;
  try {
    const r = await api(`/api/p/${S.project}/plannode`, { action: 'remove', node: id });
    if (S.selected && S.selected.kind === 'plan' && S.selected.id === id) S.selected = null;
    await afterPlanNode(r);
    say(`Removed plan node ${id}` + (r.bundle ? '' : ' (the plan pane updates when the running build ends)'));
  } catch (e) {
    say(e.message, true);
  }
}
// after Add node / Remove node: the plan read again, the file with its new marker, the check
async function afterPlanNode(r) {
  const [info, plan] = await Promise.all([api(`/api/p/${S.project}/manifest`), api(`/api/p/${S.project}/plan`)]);
  S.manifest = info.manifest; S.repo = info.repo; S.plan = plan;
  if (r.file && r.sha) await syncFromDisk(r.file, r.sha);
  await refreshPlanCheck();
  render();
}

// ---- goal data: a plan node's writing-loop goal, rounds and sentences (goaldata.py) ----
// the writing-loop statuses (goaldata.STATUSES), each with its mark and colour
const GOAL_STATUS = {
  'goal-set': ['○', 'st-draft'], 'angles-proposed': ['?', 'st-trial'], 'variants-requested': ['?', 'st-trial'],
  'angle-chosen': ['◐', 'st-live'], 'plan-checked': ['◐', 'st-live'], decomposed: ['◐', 'st-live'],
  scaffolded: ['◐', 'st-live'], written: ['●', 'st-live'], done: ['✓', 'st-done'],
  cap: ['!', 'st-trial'], replan: ['↻', 'st-trial'], 'scaffold-failed': ['✗', 'st-stale'],
  'critic-failed': ['✗', 'st-stale'], 'check-failed': ['✗', 'st-stale'],   // status edit
};
// a plan node's goal data (its <id>.goal.json, read at publish), or null; {error} when the file is not format v1
const goalOf = (n) => (n && n.goal && !n.goal.error ? n.goal : null);
function goalText(g) { return (g.takeaway && g.takeaway.text) || g.goal || ''; }

// ---- status edit: change a node's status from the page --------------------------------
// The plan pane's status icons, the detail panel's status chips and a right-click on a
// status mark (statusmarks.js) open a menu of statuses; the pick goes to the server (the
// plans tool, with its roll-up, for a plan status {kind: 'plan'}; the node's goal data for
// its writing-loop status {kind: 'goal'}), then the plan is fetched again. The server's
// lists: statusedit.PLAN_STATUSES, goaldata.STATUSES.
const PLAN_STATUSES = ['live', 'trial', 'done', 'stale', 'draft', 'backlog', 'redo'];
const GOAL_STATUSES = ['goal-set', 'angles-proposed', 'variants-requested', 'angle-chosen', 'plan-checked', 'decomposed',
  'scaffolded', 'written', 'done', 'cap', 'replan', 'scaffold-failed', 'critic-failed', 'check-failed'];
const editNode = (sel) => (sel.kind === 'plan' ? S.plan.nodes[sel.id] : (goalOf(S.plan.nodes[sel.id]) || {}).goal);
function openStatusMenu(sel, anchor) {
  const n = editNode(sel);
  if (!n) return;
  const items = sel.kind === 'plan' ? PLAN_STATUSES.map((v) => ({ value: v, mark: STATUS_MARK[v], cls: 'st-' + v }))
    : GOAL_STATUSES.map((v) => ({ value: v, mark: GOAL_STATUS[v][0], cls: GOAL_STATUS[v][1] }));
  const title = (S.plan.nodes[sel.id] || {}).title || sel.id;
  statusMenu(anchor, { label: sel.kind === 'plan' ? `Status of ${title}` : `Writing-loop status of ${title}`, items, current: n.status,
                       pick: (status) => setStatus(sel, status) });
}
// a status icon that opens the menu (a click on it does not select the row)
function statusEditButton(sel, inner, cls = '') {
  return h('button', { type: 'button', class: 'status-edit ' + cls, 'aria-haspopup': 'menu', title: 'Change the status',
    'aria-label': `Change the status (${(editNode(sel) || {}).status || 'none'})`, dataset: { statusEdit: sel.id, statusKind: sel.kind },
    onclick: (ev) => { ev.stopPropagation(); openStatusMenu(sel, ev.currentTarget); } }, inner);
}
async function setStatus(sel, status) {
  try {
    const r = await api(`/api/p/${S.project}/status`, { kind: sel.kind, node: sel.id, status });
    const [info, plan] = await Promise.all([api(`/api/p/${S.project}/manifest`), api(`/api/p/${S.project}/plan`)]);
    S.manifest = info.manifest; S.repo = info.repo; S.plan = plan;
    render();
    say(r.changed.map((c) => `${c.id}: ${c.was || 'none'} → ${c.status}`).join(' · ') +
        (r.bundle ? '' : ' (the plan pane updates when the running build ends)'));
  } catch (e) {
    say(e.message, true);
  }
}

function statusMark(g) {   // a writing-loop status's mark
  const [mark, cls] = GOAL_STATUS[g.status] || ['?', 'st-none'];
  return h('span', { class: 'status ' + cls, title: g.status }, mark);
}

function anglesChip(unit) {
  const angles = S.angles[unit];
  if (!angles || !angles.proposals.length) return null;
  return h('span', { class: 'chip' + (angles.choice ? ' ok' : ''), title: angles.choice ? 'An angle is chosen' : 'Angles proposed, none chosen' },
    (angles.choice ? '✓ ' : '') + angles.proposals.length + ' angle' + (angles.proposals.length > 1 ? 's' : ''));
}

// The hitl items: list, detail panel with verdicts, going to a place (hitlpane.js).
const hitl = hitlPane({
  S, select: (sel) => select(sel), isSelected, threadsOn, commentChip, openFile, goRange, say, when,
  threadView: (t) => threadView(t), composer: (label, anchor) => composer(label, anchor),
  act: (path, body, done) => act(path, body, done), showPage: (page, go) => showPage(page, 0, go),
  redraw: () => drawDetail(true),
});

// ---- selection --------------------------------------------------------------
// Selecting never changes the layout: a hidden pane stays hidden, a shown one shows the selection.
// opts.stay (an editor comment mark, whose click itself goes to the PDF place): select only;
// opts.quiet (a PDF pin): the PDF scrolls only when the place is off screen.
async function select(sel, opts = {}) {
  S.selected = sel;
  S.pinIdle = false;   // a click elsewhere on the PDF greys the selected comment's pin again
  keepPlace();
  // a thread opened: its own view (a draft's box made from a selection is shown as the draft once opened)
  const d = $('detail');
  if (sel.kind === 'thread' && !d.querySelector(`:scope > .thread-detail[data-thread="${sel.id}"], textarea[data-draft="${sel.id}"]`)) {
    loadDetail('thread:' + sel.id, `thread/${sel.id}`).catch((e) => say(e.message, true));
  }
  render();
  // selected from the source or the PDF: its row in the lists is scrolled into view
  for (const row of document.querySelectorAll('#list .row.selected, #side-list .row.selected, #comments-list .row.selected')) row.scrollIntoView({ block: 'nearest' });
  if (opts.stay) return;
  const t = sel.kind === 'thread' ? S.threads.find((x) => x.id === sel.id)
    : { anchor: { plan: { type: 'plan', node: sel.id }, hitl: { type: 'hitl', item: sel.id } }[sel.kind] };
  try {
    // plan nodes, hitl items, status marks and comments alike: a hidden PDF stays hidden
    if (t && t.anchor) await goAnchor(t, { stay: true, quiet: opts.quiet });
  } catch (e) {
    say(e.message, true);
  }
}

// the \label key a plan place goes to when its line typesets nothing: a label place's own; an inherited
// place's (plantree.py: its parent's file and line) that of the labelled ancestor it comes from
function placeLabel(src) {
  for (let p = src, seen = 0; p && seen < 50; seen++) {
    if (p.how === 'label') return p.label ? { label: p.label } : {};
    if (p.how !== 'inherited' || !p.from) return {};
    const up = planPlace(S.plan.nodes[p.from]);
    if (!up || up.file !== src.file || up.line !== src.line) return {};
    p = up;
  }
  return {};
}

async function goAnchor(t, go = {}) {   // go.stay (selecting an item): a hidden PDF stays hidden; go.quiet: see forward
  const a = t.anchor;
  if (a.type === 'source') {
    const at = t.at || a;
    if (await openFile(a.file, { line: at.line, end: at.end_line, keep: true })) forward(a.file, at.line, go);
  } else if (a.type === 'pdf') {   // an older comment on a PDF spot: its spot, no source place
    showPage(a.page, a.y, go);
  } else if (a.type === 'plan') {
    const src = planPlace(S.plan.nodes[a.node] || { id: a.node });
    if (src && !src.missing && S.files.has(src.file) && src.live && src.how === 'marker') {
      await goLines(src.file, src.line, src.end_line || src.line, go);
    } else if (src && !src.missing && S.files.has(src.file) && src.live) {   // a label or heading on disk now: its PDF place by forward search
      const line = await openFile(src.file, { line: src.line, keep: true });
      if (typeof line === 'number') forward(src.file, line, { keep: true, ...go, ...placeLabel(src) });
    } else if (src && !src.missing && S.files.has(src.file)) {
      await goSource(src.file, src.line || 1, { keep: true, ...go, ...placeLabel(src) });
    }
  } else if (a.type === 'hitl') {
    await hitl.go(S.hitl.items.find((i) => i.id === a.item), 0, go);
  }
}

function updatePins() {
  if (commentMarks) commentMarks.select(!S.pinIdle && S.selected && S.selected.kind === 'thread' ? S.selected.id : null);
  if (!pdf) return;
  // every comment on source text or (made before comments in the PDF went on its words) a PDF
  // spot, the resolved ones too (a grey glyph), whatever the "open only" filter of the list; a
  // source comment's icon sits just after its text's end when the last build marked it there
  // (t.mark, from the server: only while its anchor is the range that build compiled), centred
  // on that typeset line, as the editor shows it after the text; else (made since, or no safe
  // place for a mark) after the end of the first typeset line of its text (SyncTeX), centred on
  // that line, several on one line side by side; no pin when that line is not in the last
  // build (new or changed since). An older comment on a PDF spot: at the spot it was put on.
  const taken = new Map();
  const spot = (t) => {
    if (t.anchor.type === 'pdf') return { page: t.anchor.page, x: t.anchor.x, y: t.anchor.y };
    if (t.anchor.type === 'source' && t.mark) {   // the build's mark at the text's end (commentmarks.py): just after it
      const box = pdf.pageBox(t.mark.page), m = t.mark;
      if (box) return { page: m.page, x: m.x - box[0], y: box[3] - (m.y + ((m.up || 0) - (m.down || 0)) / 2), line: true };
    }
    if (t.anchor.type !== 'source' || !t.at || !S.sync) return null;
    const rects = lineRects(t.anchor.file, pubLineOf(t.anchor.file, t.at.line));
    const r = rects.find((q) => q.w > 0) || rects[0];
    if (!r) return null;
    const key = [r.page, r.x + r.w, r.y].join();
    const k = taken.get(key) || 0;
    taken.set(key, k + 1);
    return { page: r.page, x: r.x + r.w + 4 + 14 * k, y: r.y + r.h / 2, line: true };   // on the line's middle (r.y is its top)
  };
  pdf.setPins(S.threads.filter(() => !S.commentsHidden).map((t) => [t, spot(t)]).filter(([, at]) => at).map(([t, at]) => ({
    id: t.id, ...at, resolved: t.status === 'resolved', draft: t.status === 'draft',
    active: !S.pinIdle && S.selected && S.selected.kind === 'thread' && S.selected.id === t.id,
    label: t.status === 'draft' ? `Draft comment: ${t.messages[0].text.slice(0, 120)}` : `${t.messages[0].author}: ${t.messages[0].text.slice(0, 120)}`,
  })));
}

// A comment made in the PDF is on the source words there: the build's word marks map the
// selection (or the clicked word) to its source range (server: commentmarks.Words.select).
// a, b: {page, x, y} in PDF points from the page's top left; opts.ask: a chat with Claude
async function pdfWords(a, b, opts = {}) {
  const at = (p) => { const box = pdf.pageBox(p.page); return { page: p.page, x: p.x + box[0], y: box[3] - p.y }; };
  try {
    const w = await api(`/api/p/${S.project}/pdfwords`, { from: at(a), to: at(b) });
    compose({ kind: 'source', file: w.file, line: w.line, ch: w.ch, end_line: w.end_line, quote: w.quote,
              base: w.base, start: w.start, end: w.end, ...(opts.ask ? { ask: true } : {}) });
  } catch (e) { say(e.message, true); }
}

// Redraw what shows the selection: the lists, the detail panel and the PDF pins.
// force false (a poll): the detail panel waits while a confirmation or a composition holds it (busyTyping).
function render(force = true) { drawList(); syncSelection(); drawDetail(force); updatePins(); if (diffDesk) diffDesk.update(); /* diff gutter */
  if (statusMarks) statusMarks.update(); /* status marks */ }

// A new comment on source text (selected in the editor or in the PDF): its composer (the
// server's, render.py new_comment), focused once it is in.
function compose(sel) {
  S.selected = sel;
  ensureDetail();
  render();
  loadCompose(sel).then(() => {
    const area = S.selected === sel && $('detail').querySelector('form.new-comment textarea');
    if (area) area.focus();
  }).catch((e) => say(e.message, true));
}

// ---- the comments pane: rendered on the server (render.py), swapped in by htmx ----------
// The comments list and a thread's detail are the server's HTML: each action is a form or
// button posted by htmx, whose answer puts the list and the detail as they now are in place.
// The page's code only shows or hides them, tells the server what is selected (#sel-thread),
// reads the threads the list carries (#threads-json) for the marks, pins and the panes it
// still draws, and keeps what htmx does not: Ctrl+Enter, the confirmations' Esc and Cancel,
// a chip's Details, the reply boxes' unsent text across threads.
const ui = (path) => `/api/p/${S.project}/ui/${path}`;
let urlThread = new URLSearchParams(location.search).get('thread');   // the thread the page was loaded with (loadProject)
const detailLoad = { key: null, promise: null };
// load fragment `path` into the detail panel, once per `key` at a time
function loadDetail(key, path) {
  if (detailLoad.key === key) return detailLoad.promise;
  detailLoad.key = key;
  detailLoad.promise = htmx.ajax('GET', ui(path), { source: '#detail', target: '#detail', swap: 'innerHTML' })
    .finally(() => { if (detailLoad.key === key) detailLoad.key = null; });
  return detailLoad.promise;
}
// what the detail panel shows of the server's: 'thread:ID' (a thread, or a draft's composer),
// 'source:...' (a new comment's composer), or null (the page's own drawing, or nothing)
function detailKey() {
  const d = $('detail');
  const t = d.querySelector(':scope > .thread-detail');
  if (t) return 'thread:' + t.dataset.thread;
  const draft = d.querySelector('#composer-draft input[name=draft]');
  if (draft && draft.value) return 'thread:' + draft.value;
  return d.querySelector('form.new-comment') ? d.dataset.compose || 'source:?' : null;
}
function composeAnchor(sel) {
  return { type: 'source', file: sel.file, line: sel.line, ch: sel.ch, end_line: sel.end_line, quote: sel.quote,
           ...(sel.base ? { base: sel.base, start: sel.start, end: sel.end } : { sha: sel.sha, dirty: sel.dirty }) };
}
function loadCompose(sel) {
  const anchor = composeAnchor(sel), key = 'source:' + JSON.stringify([anchor, !!sel.ask]);
  if (detailLoad.key === key) return detailLoad.promise;
  if (detailKey() === key) return Promise.resolve();
  $('detail').dataset.compose = key;
  return loadDetail(key, `compose?anchor=${encodeURIComponent(JSON.stringify(anchor))}${sel.ask ? '&ask=1' : ''}`);
}
// the selected thread as the server should know it (sent with every htmx request), its row
// marked, and in the URL (?thread=), so a reload renders it in the page
function syncSelection() {
  const id = S.selected && S.selected.kind === 'thread' ? S.selected.id : '';
  $('sel-thread').value = id;
  for (const row of document.querySelectorAll('#comments-list .thread-row')) row.classList.toggle('selected', row.dataset.id === id);
  if (!placed) return;   // the URL's thread is still to be selected (loadProject)
  const url = new URL(location.href);
  if (S.project) url.searchParams.set('project', S.project);
  if (id) url.searchParams.set('thread', id); else url.searchParams.delete('thread');
  if (url.href !== location.href) history.replaceState(history.state, '', url);
}
// the comments list fetched again (htmx; a 304 when it did not change); the first time, the
// one rendered in the page is used as it is
function reloadComments() {
  if (!S.project) return Promise.resolve();
  const list = $('comments-list');
  if (S.listFresh && list && list.dataset.project === S.project) { S.listFresh = false; readThreads(); return Promise.resolve(); }
  S.listFresh = false;
  return htmx.ajax('GET', ui('comments'), { source: '#comments-list', target: '#comments-list', swap: 'outerHTML' })
    .then(() => { readThreads(); });
}
// the threads the comments list carries (#threads-json), when new: S.threads, and what shows them updated
let threadsStamp = null;
function readThreads() {
  const el = document.getElementById('threads-json'), list = $('comments-list');
  if (!el || !S.project || !list || list.dataset.project !== S.project || el.dataset.stamp === threadsStamp) return;
  threadsStamp = el.dataset.stamp;
  const was = S.threads;
  S.threads = JSON.parse(el.textContent);
  document.dispatchEvent(new CustomEvent('desk:threads', { detail: { was } }));
}
// desk:threads: the marks, pins, plan tree and counts; the detail panel when it shows a thread that changed
function onThreads(was) {
  drawList(); syncSelection(); drawCommentMarks(); updatePins();
  if (groundingMarks) groundingMarks.refreshPop();
  if (statusMarks) statusMarks.update();
  const sel = S.selected;
  if (sel && (sel.kind === 'plan' || sel.kind === 'hitl')) {   // the panes the page still draws
    if (JSON.stringify(withoutSteps(was)) !== JSON.stringify(withoutSteps(S.threads))) drawDetail(false);
    else for (const t of S.threads) if (t.request) updateChips(t);   // only a step: the chips in place
  } else if (sel && sel.kind === 'thread' && detailKey() === 'thread:' + sel.id) {
    const now = S.threads.find((t) => t.id === sel.id), before = (was || []).find((t) => t.id === sel.id);
    const root = $('detail').querySelector(':scope > .thread-detail'), shown = root ? root.dataset.status : 'draft';
    if (!now || now.status !== shown) loadDetail('thread:' + sel.id + ':' + (now ? now.status : 'gone'), `thread/${sel.id}`);
    else if (root && JSON.stringify(now) !== JSON.stringify(before)) htmx.trigger('#thread-view', 'desk-refresh');
  }
}

// ---- detail panel -----------------------------------------------------------
// A delete or Stop waiting for its confirmation, or an input method composing in a text box
// of the detail panel: a redraw now would disturb it. A box merely in use does not hold the
// redraw back: the redraw keeps its text, focus, caret, selection and scroll (drawDetail), so
// Claude's answer shows while the caret rests in the reply box (where Ctrl+Enter leaves it).
let composing = false;   // compositionstart .. compositionend in the detail panel (wire)
function busyTyping() {
  return composing || !!$('detail').querySelector('.msg-confirm');
}
let detailBehind = false;   // a redraw of the detail panel skipped (busyTyping): done when that ends
let redrawing = false;      // drawDetail taking the old boxes away: their blur is not the reviewer leaving
// what held a redraw back ended (a confirmation answered or cancelled, a composition ended, the
// focus gone): the redraw skipped meanwhile happens now, not at the next poll
function catchUp() { setTimeout(() => { if (detailBehind && !busyTyping()) drawDetail(); }, 0); }

// a text box of the detail panel, by the selection drawn, label and thread: what is
// typed in it survives a redraw of the same selection (another box posted, a refresh)
function draftKey(el) {
  const thread = el.closest('[data-thread]');
  return JSON.stringify([$('detail').dataset.sel, el.getAttribute('aria-label'), thread && thread.dataset.thread]);
}

// force: redraw even while held back (busyTyping; the user's own action). The scroll position
// is kept when the selection drawn is the same one (a refresh), and starts at the top
// only for another selection.
function drawDetail(force) {
  const sel0 = S.selected;
  if (sel0 && sel0.kind === 'thread') {   // the server's (render.py thread_detail)
    if (detailKey() !== 'thread:' + sel0.id) loadDetail('thread:' + sel0.id, `thread/${sel0.id}`).catch((e) => say(e.message, true));
    return;
  }
  if (sel0 && sel0.kind === 'source') { loadCompose(sel0).catch((e) => say(e.message, true)); return; }   // render.py new_comment
  if (!force && busyTyping()) { detailBehind = true; return; }
  detailBehind = false;
  const box = $('detail');
  delete box.dataset.compose;
  const scroll = box.dataset.sel === JSON.stringify(S.selected) ? box.scrollTop : 0;
  const boxes = () => box.querySelectorAll('textarea, input[type=text]');
  const drafts = new Map([...boxes()].filter((el) => el.value).map((el) => [draftKey(el), el.value]));
  const active = box.contains(document.activeElement) ? document.activeElement : null;
  const focused = active && draftKey(active);
  const caret = active && active.matches('textarea, input[type=text]')
    ? [active.selectionStart, active.selectionEnd, active.selectionDirection, active.scrollTop] : null;
  redrawing = true;
  try { box.textContent = ''; } finally { redrawing = false; }
  box.dataset.sel = JSON.stringify(S.selected);
  const sel = S.selected;
  if (!sel) {
    box.append(h('p', { class: 'muted' }, 'Select a plan node, an item to decide, or a comment.'));
  } else if (sel.kind === 'plan') {
    detailPlan(box, S.plan.nodes[sel.id]);
  } else if (sel.kind === 'hitl') {
    hitl.detail(box, S.hitl.items.find((i) => i.id === sel.id));
  }
  for (const el of boxes()) {
    const key = draftKey(el);
    // a draft's box (data-draft) shows the server's text, which may be behind what was typed
    if ((!el.value || el.dataset.draft) && drafts.has(key)) el.value = drafts.get(key);
    if (key !== focused) continue;
    el.focus({ preventScroll: true });   // the box in use: as it was, its caret and selection too
    if (caret && caret[1] <= el.value.length) { el.setSelectionRange(caret[0], caret[1], caret[2] || 'none'); el.scrollTop = caret[3]; }
  }
  box.scrollTop = scroll;
}

function detailPlan(box, n) {
  if (!n) { box.append(h('p', { class: 'muted' }, 'This plan node is not in the published plan tree.')); return; }
  box.append(h('h2', {}, n.title));
  box.append(h('p', { class: 'meta' }, statusEditButton({ kind: 'plan', id: n.id },   // status edit: the chip opens the menu
      h('span', { class: 'status st-' + n.status }, (STATUS_MARK[n.status] || '?') + ' ' + n.status), 'status-chip'),
    n.note ? ' · ' + n.note : ''));
  // plan places (plantree.py resolve_sources): exact, inherited from the parent, or no place;
  // a marker node's from the check of the files on disk (planPlace)
  const src = planPlace(n);
  box.append(h('p', { class: 'meta muted' }, n.id,
    src && !src.missing ? [' · ',
      h('a', { href: '#', onclick: (ev) => { ev.preventDefault(); select({ kind: 'plan', id: n.id }); } },
        `${src.file}:${src.line}${src.end_line > src.line ? '-' + src.end_line : ''}`)]
      : src && src.file ? ` · ${src.file}` : ''));
  if (src && (src.missing || src.how === 'inherited')) box.append(placeNotice(src));
  if (src && src.live && src.removed) {
    box.append(h('p', {}, h('button', { type: 'button', class: 'remove-node', onclick: () => removeNode(n.id) }, 'Remove node')));
  }
  box.append(h('h3', {}, 'Comments'));
  for (const t of threadsOn({ type: 'plan', node: n.id })) box.append(threadView(t));
  // "Add as angle": the text in the node's comment box becomes an angle of the unit plan:<id>, not a comment
  box.append(composer('Comment on this node', { type: 'plan', node: n.id }, { angle: 'plan:' + n.id }));
  box.append(goalTab(n, src));
  if (n.body) box.append(h('details', { class: 'body' }, h('summary', {}, 'Plan text'), h('pre', {}, n.body)));
}

// ---- Goal tab: under a plan node's comments -----------------------------------------
// The goal (the takeaway, one sentence), saved to the node's goal data
// (POST goal/<id>; goaldata.set_goal, which makes the file when missing); the goal data
// (goalView); the angles (anglesView: choosing one writes it into the goal data too);
// "Ask Claude for angles" and "Write paragraph": each a Claude chat on the node with the
// desk's fixed request (POST goal/<id>/angles or /write), shown with the node's comments.
// Write paragraph needs a goal and the node's marker above a paragraph or bare (its place on disk now).
function goalTab(n, src) {
  const g = goalOf(n);
  const goal = (g && g.goal) || {};
  const box = h('section', { class: 'goal-tab', dataset: { node: n.id } });
  if (n.goal && n.goal.error) box.append(h('p', { class: 'notice', role: 'note' }, `Goal data: ${n.goal.error}.`));
  if (g) goalView(box, n, g); else box.append(h('h3', {}, 'Goal'));
  const text = h('textarea', { rows: 2, 'aria-label': 'Goal', placeholder: 'The takeaway: one sentence the reader comes away with' }, goal.goal || '');
  box.append(h('form', { class: 'goal-form', onsubmit: async (ev) => {
    ev.preventDefault();
    if (!text.value.trim()) { say('Write the goal first: the takeaway, one sentence', true); return; }
    try {
      const r = await api(`/api/p/${S.project}/goal/${encodeURIComponent(n.id)}`, { goal: text.value });
      await reloadPlan();
      render();
      say(`Goal of ${n.id} saved in its goal data (${r.goal.status})` + (r.bundle ? '' : ' (the plan pane updates when the running build ends)'));
    } catch (e) { say(e.message, true); }
  } }, h('label', { class: 'meta' }, 'Goal'), text,
    h('div', { class: 'buttons' }, h('button', { type: 'submit', class: 'save-goal' }, g && goal.goal ? 'Save goal' : 'Set goal'))));
  box.append(anglesView('plan:' + n.id, g));
  const placed = !!src && src.how === 'marker' && !src.missing;
  const ask = (action, what) => async () => {
    const out = await act(`goal/${encodeURIComponent(n.id)}/${action}`, {});
    if (out) say(out.created ? `Asked Claude: ${what}` : `Already asked Claude: ${what}`);
  };
  const why = !goal.goal ? 'Set the goal first' : !placed ? 'The node\'s marker must be above a paragraph, or followed by a blank line for a paragraph not written yet' : '';
  box.append(h('div', { class: 'buttons goal-actions' },
    h('button', { type: 'button', class: 'ask-angles', disabled: !goal.goal, title: goal.goal ? 'A Claude chat on this node: propose angles for its goal' : 'Set the goal first',
      onclick: ask('angles', `angles for ${n.id}`) }, 'Ask Claude for angles'),
    h('button', { type: 'button', class: 'write-paragraph', disabled: !!why,
      title: why || 'A Claude chat on this node: run the write-paragraph loop for it (plan status trial once written)',
      onclick: ask('write', `write the paragraph of ${n.id}`) }, 'Write paragraph')));
  return box;
}
// the plan (statuses and goal data) and the manifest read again after a change to them
async function reloadPlan() {
  const [info, plan] = await Promise.all([api(`/api/p/${S.project}/manifest`), api(`/api/p/${S.project}/plan`)]);
  S.manifest = info.manifest; S.repo = info.repo; S.plan = plan;
}

// plan places: a node that names no place and is no heading shows its parent's
// place (source.how "inherited", a rule); a node with no place says why (plantree.py).
function placeNotice(src) {
  const parent = src.from && S.plan.nodes[src.from];
  const text = src.how === 'inherited'
    ? `Inherited from ${parent ? parent.title : src.from}: ${src.reason}.`
    : `No place: ${src.reason}.`;
  return h('p', { class: 'notice place-notice', role: 'note' }, text);
}

// A plan node's goal data (goaldata.py): its writing-loop status (the chip opens the
// status menu), the unit's facts, takeaway and links, the angle chosen in the
// goal data, its sentence goals, and the document context on the node that holds it.
function goalView(box, n, gd) {
  const g = gd.goal;
  box.append(h('h3', {}, 'Goal'));
  box.append(h('p', { class: 'meta goal-meta' }, statusEditButton({ kind: 'goal', id: n.id }, [statusMark(g), ' ', g.status || 'no status'], 'status-chip'),   // status edit
    [...new Set([g.unit, g.role, g.shape, g.function].filter(Boolean))].map((x) => ' · ' + x)));
  box.append(h('p', { class: 'takeaway' }, goalText(g) || '(none yet)'));
  if (g.takeaway && g.takeaway.motivation) box.append(h('p', { class: 'meta muted' }, 'Motivation: ' + g.takeaway.motivation));
  if (g.goal && g.takeaway && g.takeaway.text && g.goal !== g.takeaway.text) box.append(h('p', { class: 'meta' }, 'Goal: ' + g.goal));
  const links = [['Builds on', g.builds_on], ['Prepares', g.prepares], ['Narrative', g.narrative]].filter((x) => x[1]);
  if (links.length) box.append(h('ul', { class: 'meta' }, links.map(([k, v]) => h('li', {}, `${k}: ${v}`))));
  if (g.angle && g.angle.chosen) {
    const a = gd.rounds.flatMap((r) => r.angles).find((x) => x.id === g.angle.chosen);
    box.append(h('p', { class: 'meta ok-text' }, 'In the goal data: angle ', g.angle.chosen,
      a ? ` (${a.label})` : '', g.angle.text ? `: ${g.angle.text}` : '', g.angle.chosen_by ? `, chosen by ${g.angle.chosen_by}` : ''));
  }
  if (gd.sentences.length) {
    box.append(h('h3', {}, 'Sentences'), h('ol', { class: 'sentences' }, gd.sentences.map((x) => h('li', { dataset: { id: x.id || '' } },
      statusMark(x), ' ', goalText(x) || '(no goal yet)', x.role ? h('span', { class: 'muted small' }, ' · ' + x.role) : null))));
  }
  const ctx = gd.context;
  if (ctx && Object.keys(ctx).length) {
    box.append(h('details', { class: 'goal-context' }, h('summary', {}, 'Document context'),
      h('ul', { class: 'meta' }, Object.entries(ctx).filter(([, v]) => typeof v === 'string').map(([k, v]) => h('li', {}, `${k}: ${v}`)))));
  }
}

// A review action: post, then fetch the comments and angles again and redraw.
// `done(result)` runs before the refresh (to clear a box or change the selection).
async function act(path, body, done) {
  try {
    const out = await api(`/api/p/${S.project}/${path}`, body);
    if (done) await done(out);
    await refreshReview(true);
    return out;
  } catch (e) { say(e.message, true); return null; }
}

// The sparkles badge of a chat with Claude (a thread opened with "Ask Claude").
function claudeBadge() {
  const b = h('span', { class: 'claude-badge', title: 'Chat with Claude', role: 'img', 'aria-label': 'Chat with Claude' });
  b.innerHTML = SPARKLES;
  return b;
}

// ---- drafts: a comment being written, kept on the server (store.py Drafts) ------------
// What is typed in a new comment's box is saved as its author's draft DRAFT_WAIT ms after the
// last key and at once when the box loses the focus (leaving it: a selection elsewhere, a click
// in the PDF): a thread with status "draft", which only its author is sent, never queued for
// Claude. An empty box makes no draft, and a draft whose box is left empty is deleted. The
// draft shows as an outline comment glyph in the editor and the PDF and as a Draft row in the
// comments list; opening it (draftView) gives the same box with its text, to post (submit:
// an ordinary comment, queued for Claude as any) or delete. A selection's box whose draft is
// made becomes that draft's view (the selection is the draft's thread), so a redraw keeps it.
// All the draft requests go one after another (draftOp), the writer of a box (its anchor's, or
// once made its draft's) outlives a redraw of the box, so one box makes one draft.
const DRAFT_WAIT = 800;
let draftChain = Promise.resolve();
const writers = new Map();   // JSON([anchor, ask]) or 'draft:<id>' -> {id, last, timer}
function draftOp(fn) {
  const next = draftChain.then(fn).catch((e) => say(e.message, true));
  draftChain = next;
  return next;
}
// a draft posted or deleted: its writers go (a box still showing keeps its writer, which now
// saves nothing of that draft: no timer, no id), and it leaves the list, the editor and the PDF at once
function forgetDraft(id) {
  for (const [key, w] of writers) if (w.id === id) { writers.delete(key); clearTimeout(w.timer); w.timer = 0; w.id = null; w.last = ''; }
  if (!S.threads.some((t) => t.id === id && t.status === 'draft')) return;
  S.threads = S.threads.filter((t) => t.id !== id);
  drawList(); drawCommentMarks(); updatePins();
  reloadComments().catch(() => {});
}
// one's draft on a plan node or hitl item (their composers show it): its anchor and kind
function myDraft(anchor, ask) {
  if (anchor.type !== 'plan' && anchor.type !== 'hitl') return null;
  return S.threads.find((t) => t.status === 'draft' && t.anchor.type === anchor.type && !!t.claude_chat === !!ask &&
    (anchor.type === 'plan' ? t.anchor.node === anchor.node : t.anchor.item === anchor.item)) || null;
}
// a source anchor as sent: its place was taken from the editor's copy of the file; edited since? (sha, dirty)
// (from the PDF's words: the range of the text the build compiled, `base`; the server checks it)
function sentAnchor(anchor) {
  const doc = anchor.type === 'source' && S.docs.get(anchor.file);
  return anchor.type === 'source' && !anchor.base ? { ...anchor, dirty: anchor.dirty || !doc || doc.dirty || doc.sha !== anchor.sha } : anchor;
}
// save box `text` of a composer (anchor, opts) into its writer's draft now; `leaving`: the box lost the focus
async function writeDraft(w, anchor, opts, text, leaving) {
  const value = text.value;
  if (w.failed || w.posting || value === w.last) return;   // posting: the post sends the text, no save of it after
  if (!value.trim()) {   // empty: no draft; one made already goes once the box is left
    if (!leaving || !w.id) return;
    await api(`/api/p/${S.project}/comments/${w.id}/discard`, {});
    forgetDraft(w.id);
    w.id = null; w.last = '';
  } else if (w.id) {
    let t;
    try {
      t = await api(`/api/p/${S.project}/comments/${w.id}/draft`, { text: value });
    } catch (e) {   // 409: posted or deleted already (another tab): nothing to save into
      if (e.status !== 409) throw e;
      forgetDraft(w.id);
      return;
    }
    w.last = value;
    S.threads = S.threads.map((x) => x.id === t.id ? { ...x, messages: t.messages, updated: t.updated } : x);
    reloadComments().catch(() => {});   // only its text changed: its row
    return;
  } else {
    let t;
    try {
      t = await api(`/api/p/${S.project}/comments/drafts`, { anchor: sentAnchor(anchor), text: value, ...(opts.ask ? { ask_claude: true } : {}) });
    } catch (e) {   // e.g. the file has unsaved edits: the box keeps the text, posting says the same
      w.failed = true;
      say(`Not kept as a draft: ${e.message}`, true);
      return;
    }
    w.id = t.id; w.last = value;
    writers.set('draft:' + t.id, w);
    S.threads = [...S.threads, t];
  }
  await refreshReview(false);   // made or gone: its place (at), marks, pins and row
}

// opts.ask: a chat with Claude (sparkles): the thread's messages go to Claude without @claude
// opts.angle: a plan node's angle unit: "Add as angle" posts the box's text as an angle of it (angles/<unit>/propose)
// (a plan node's or hitl item's box: one's draft there shows in it, myDraft; a new comment on source
// text and a draft opened are the server's: render.py composer)
function composer(label, anchor, opts = {}) {
  const draft = myDraft(anchor, opts.ask);
  const key = draft ? 'draft:' + draft.id : JSON.stringify([anchor, !!opts.ask]);
  if (!writers.has(key)) writers.set(key, { id: draft ? draft.id : null, last: draft ? draft.messages[0].text : '', timer: 0 });
  const w = writers.get(key);
  const save = (leaving) => { clearTimeout(w.timer); w.timer = 0; return draftOp(() => writeDraft(w, anchor, opts, text, leaving)); };
  const text = h('textarea', { rows: 3, 'aria-label': label, onkeydown: sendOnCtrlEnter,
    dataset: draft ? { draft: draft.id } : {},
    oninput: () => { clearTimeout(w.timer); w.timer = setTimeout(() => save(false), DRAFT_WAIT); },
    // left for a button of its own form (post, delete, add as angle): that button's action deals with the text
    onblur: (ev) => { if (!redrawing && !text.form.contains(ev.relatedTarget) && (w.timer || (w.id && !text.value.trim()))) save(true); },
    placeholder: opts.ask ? `Ask Claude about this… (${modelName(S.defaultModel)}; @claude, @opus or @fable picks another)` : 'Write a comment. Mention @claude, @opus or @fable to ask Claude.' },
    draft ? draft.messages[0].text : '');
  const form = h('form', { class: 'composer' + (opts.ask ? ' ask-claude' : '') + (opts.angle ? ' node-comment' : ''), onsubmit: async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    if (form.dataset.busy || !text.value.trim()) return;
    form.dataset.busy = '1';   // sending: the button and Ctrl+Enter wait for it
    clearTimeout(w.timer); w.timer = 0;
    w.posting = true;   // no draft save from now on (writeDraft): one arriving after the post would find no draft
    try {
      await draftChain;   // a draft being saved: posted once it is
      const done = (t) => {
        text.value = '';
        forgetDraft(t.id);
      };
      // a draft: posted as it is now (store.submit_draft); else a new comment
      const t = w.id ? await act(`comments/${w.id}/submit`, { text: text.value }, done)
        : await act('comments', { anchor: sentAnchor(anchor), text: text.value, ...(opts.ask ? { ask_claude: true } : {}) }, done);
      if (t) say(opts.ask ? 'Asked Claude' : 'Comment added');
    } finally { delete form.dataset.busy; w.posting = false; }
  } }, opts.ask ? h('div', { class: 'ask-head' }, claudeBadge(), 'Ask Claude', h('span', { class: 'muted ask-model' }, ' · ' + modelName(S.defaultModel))) : null, text);
  const discard = w.id || draft ? h('button', { type: 'button', class: 'quiet discard-draft', title: 'Delete this draft', onclick: () => {
    clearTimeout(w.timer); w.timer = 0;
    draftOp(async () => {
      const id = w.id || (draft && draft.id);
      if (w.id) {   // (left empty, it went already as the box lost the focus)
        await api(`/api/p/${S.project}/comments/${w.id}/discard`, {});
        forgetDraft(w.id);
      }
      w.id = null; w.last = '';
      text.value = '';
      if (S.selected && S.selected.kind === 'thread' && S.selected.id === id) S.selected = null;
      say('Draft deleted');
      await refreshReview(true);
    });
  } }, 'Delete draft') : null;
  form.append(opts.angle ? h('div', { class: 'buttons' }, h('button', { type: 'submit' }, label),
    h('button', { type: 'button', class: 'add-as-angle', title: 'Add this text as an angle of the node (not a comment)', onclick: async () => {
      if (!text.value.trim()) return;
      clearTimeout(w.timer); w.timer = 0;
      await draftChain;
      // the draft of this text (if saved) is deleted by the same request that adds the angle (store.propose_angle):
      // no refresh in between can show the angle added and the box filled again from the draft
      const out = await act(`angles/${encodeURIComponent(opts.angle)}/propose`,
        { statement: text.value, outline: '', ...(w.id ? { draft: w.id } : {}) }, async () => {
          text.value = '';
          if (w.id) { forgetDraft(w.id); w.id = null; w.last = ''; }
        });
      if (out) say('Angle added');
    } }, 'Add as angle'), discard)
    : h('div', { class: 'buttons' }, h('button', { type: 'submit' }, label), discard));
  return form;
}

// Claude's answers name the model that answered (the request's mention: @opus -> "Claude · Opus").
function authorName(m) {
  return m.author === 'Claude' && m.model ? `Claude · ${m.model[0].toUpperCase()}${m.model.slice(1)}` : m.author;
}

const VERDICT_LABEL = { approve: 'Approved', revise: 'Revise requested', withdraw: 'Verdict withdrawn' };

// The unsent text of a thread's reply box, by thread id: shown again when the thread is
// opened again, kept per project in localStorage across a reload; gone once the reply is
// sent or the thread resolved.
let replyDrafts = null;   // {project, texts: {threadId: text}}
function replyStore() {
  if (!replyDrafts || replyDrafts.project !== S.project) {
    let texts = {};
    try { texts = JSON.parse(localStorage.getItem('rd-replies-' + S.project) || '{}') || {}; } catch (e) { /* private mode */ }
    replyDrafts = { project: S.project, texts };
  }
  return replyDrafts.texts;
}
function setReplyDraft(id, text) {
  const texts = replyStore();
  if (text === (texts[id] || '')) return;
  if (text) texts[id] = text; else delete texts[id];
  try { localStorage.setItem('rd-replies-' + S.project, JSON.stringify(texts)); } catch (e) { /* private mode */ }
}

// a thread under a plan node or an item to decide (the comments pane's own threads are the server's: render.py)
function threadView(t) {
  const box = h('div', { class: 'thread' + (t.status === 'resolved' ? ' resolved' : ''), dataset: { thread: t.id } });
  for (const m of t.messages) {
    const msg = h('div', { class: 'msg' + (m.author === 'Claude' ? ' claude' : ''), dataset: { msg: m.id } });
    msg.append(h('div', { class: 'msg-head' }, h('b', {}, authorName(m)), ' ', h('span', { class: 'muted' }, when(m.time)),
        m.verdict ? h('span', { class: 'chip verdict ' + m.verdict }, VERDICT_LABEL[m.verdict] || m.verdict) : null,
        S.user && m.author === S.user.name && m.author !== 'Claude' ? trashButton(t, m, msg) : null),
      h('div', { class: 'msg-text' }, m.text));
    box.append(msg);
  }
  if (t.request) box.append(requestChip(t.request, t));
  if (t.claude_chat) box.prepend(h('div', { class: 'ask-head' }, claudeBadge(), 'Chat with Claude'));
  // a resolved thread: no reply box, no Reply button and no reply draft; Reopen brings them back
  const resolved = t.status === 'resolved';
  if (resolved) setReplyDraft(t.id, '');
  const reply = resolved ? null : h('textarea', { rows: 2, placeholder: t.claude_chat ? 'Reply to Claude' : 'Reply (@claude, @opus or @fable asks Claude)', 'aria-label': 'Reply', onkeydown: sendOnCtrlEnter,
    oninput: () => setReplyDraft(t.id, reply.value) }, replyStore()[t.id] || '');
  box.append(h('form', { class: 'composer', onsubmit: async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    if (form.dataset.busy || !reply || !reply.value.trim()) return;
    form.dataset.busy = '1';   // sending: Reply and Ctrl+Enter wait for it
    try { await act(`comments/${t.id}/reply`, { text: reply.value }, () => { reply.value = ''; setReplyDraft(t.id, ''); }); } finally { delete form.dataset.busy; }
  } }, reply, h('div', { class: 'buttons' },
    resolved ? null : h('button', { type: 'submit' }, 'Reply'),
    h('button', { type: 'button', class: 'quiet',
      onclick: () => act(`comments/${t.id}/status`, { status: resolved ? 'open' : 'resolved' },
        () => { if (!resolved) { reply.value = ''; setReplyDraft(t.id, ''); } }) }, resolved ? 'Reopen' : 'Resolve'),
    t.status === 'resolved' && t.status_by ? h('span', { class: 'muted small' }, `resolved by ${t.status_by}`) : null)));
  return box;
}

// Delete a message of one's own: the trash icon asks first, in the thread (Esc or Cancel keeps it).
const TRASH = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false">' +
  '<path fill="currentColor" d="M9 3h6l1 2h4v2H4V5h4zM6 9h12l-1 12H7zm4 2v8h1.5v-8zm2.5 0v8H14v-8z"/></svg>';
// Claude's answers that go with a message (store.answers_to): those answering it and no other message left.
function answersTo(t, id) {
  const there = new Set(t.messages.map((m) => m.id).filter((x) => x !== id));
  return t.messages.filter((a) => a.author === 'Claude' && (a.answers || []).includes(id) && !a.answers.some((x) => there.has(x)));
}
function trashButton(t, m, msg) {
  const btn = h('button', { type: 'button', class: 'msg-delete', 'aria-label': 'Delete message', title: 'Delete message' });
  btn.innerHTML = TRASH;
  btn.addEventListener('click', () => {
    if (msg.querySelector('.msg-confirm')) return;
    const cancel = () => { row.remove(); btn.focus(); catchUp(); };
    const yes = h('button', { type: 'button', class: 'danger', onclick: () => act(`comments/${t.id}/delete`, { message: m.id },
      () => say(answersTo(t, m.id).length ? "Message and Claude's answer deleted" : 'Message deleted')) }, 'Delete');
    const question = answersTo(t, m.id).length ? "Delete this message and Claude's answer?" : 'Delete this message?';
    const row = h('div', { class: 'msg-confirm', role: 'group', 'aria-label': question,
      onkeydown: (ev) => { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); cancel(); } } },
      h('span', {}, question), yes, h('button', { type: 'button', class: 'quiet', onclick: cancel }, 'Cancel'));
    msg.append(row);
    yes.focus();
  });
  return btn;
}

// A pending @claude request: queued until Claude claims it (`queue claim`), then working.
// While Claude works, the session's latest step (store.step: a tool call's description,
// "Reading FILE", its latest text) shows under the line, with how long ago it started.
// Stop (thread t's request): asks first, in the chip (Esc or Cancel keeps it running); then
// POST comments/ID/stop ends the session (or takes the queued request back) and the thread
// says "Stopped by NAME."; a request that finished meanwhile is a 409, and the page refreshes.
function requestChip(r, t) {
  // the first line, Details and Stop at its end; below it the step on one line (cut with …), or,
  // while Details is open, the activity list instead, whose newest step is that one in full
  const working = r.state === 'working', open = working && activity.open.has(t.id);
  const chip = h('div', { class: 'request-chip ' + r.state, role: 'status' }, h('div', { class: 'request-line' },
    working ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : null,
    h('span', {}, working ? 'Claude is working…' : 'queued — waiting for Claude'),
    working && r.note ? h('span', { class: 'request-note' }, r.note) : null,
    r.time ? h('span', { class: 'request-since muted small' }, ' since ' + when(r.time)) : null,
    working ? h('button', { type: 'button', class: 'request-details quiet', 'aria-expanded': String(open),
      onclick: () => toggleActivity(t), title: 'What this Claude session did lately' }, open ? 'Hide details' : 'Details') : null,
    h('button', { type: 'button', class: 'request-stop', onclick: () => askStop(chip, r, t),
      title: working ? 'Stop this Claude session' : 'Cancel this request before Claude starts' }, 'Stop')),
    working && r.step && !open ? h('div', { class: 'request-step' }, h('span', { class: 'request-step-text' }, r.step),
      r.step_time ? h('span', { class: 'request-step-ago muted small', dataset: { since: r.step_time } }, ago(r.step_time)) : null)
      : null,
    open ? activityList(t.id) : null);
  return chip;
}
// Details: a working request's activity, its session's last steps (store.activity: tool calls,
// its text, subagents, its workflows' progress), newest first, each with its time. Fetched
// (comments/ID/activity) only while open: on opening and on each poll (refreshActivity).
const activity = { open: new Set(), lists: new Map() };   // thread ids open; thread id -> its steps
function activityList(id) {
  const got = activity.lists.get(id);
  if (!got) return h('div', { class: 'request-activity muted small' }, 'Loading…');
  // only steps as store.activity sends them ({time: ISO string, text}); anything else is not drawn
  const steps = (Array.isArray(got) ? got : []).filter((s) => s && typeof s.text === 'string' && s.text);
  if (!steps.length) return h('div', { class: 'request-activity muted small' }, 'No steps yet.');
  return h('ol', { class: 'request-activity', 'aria-label': 'Recent steps of this Claude session' },
    ...steps.slice().reverse().map((s) => {
      const at = typeof s.time === 'string' ? new Date(s.time) : null;   // a time it cannot read: none shown
      return h('li', {}, at && !isNaN(at) ? h('time', { class: 'muted small', datetime: s.time }, at.toLocaleTimeString()) : null,
        h('span', {}, s.text));
    }));
}
async function toggleActivity(t) {
  if (activity.open.has(t.id)) { activity.open.delete(t.id); activity.lists.delete(t.id); }
  else activity.open.add(t.id);
  updateChips(t);
  const toggle = document.querySelector(`.thread[data-thread="${t.id}"] > .request-chip .request-details`);
  if (toggle) toggle.focus();      // the button was redrawn: the focus stays on it
  if (activity.open.has(t.id)) await refreshActivity();
}
// each open Details list fetched again; a changed one replaced in place in its chips (no redraw)
async function refreshActivity() {
  for (const id of [...activity.open]) {
    const t = (S.threads || []).find((x) => x.id === id);
    if (!t || !t.request || t.request.state !== 'working') { activity.open.delete(id); activity.lists.delete(id); continue; }
    let steps;
    try { steps = await api(`/api/p/${S.project}/comments/${id}/activity`); } catch (e) { continue; }
    if (!activity.open.has(id) || JSON.stringify(steps) === JSON.stringify(activity.lists.get(id))) continue;
    activity.lists.set(id, steps);
    for (const old of document.querySelectorAll(`.thread[data-thread="${id}"] > .request-chip > .request-activity`)) {
      swapKeepingScroll(old, activityList(id), (el) => old.replaceWith(el));
    }
  }
}
// `put(fresh)` puts fresh where old is; the Details list in old (old itself or inside it) keeps
// its scroll in fresh's list: the steps the reader looks at stay in place as newer ones come on top
function swapKeepingScroll(old, fresh, put) {
  const list = (el) => el && (el.matches('.request-activity') ? el : el.querySelector('.request-activity'));
  const from = list(old), top = from ? from.scrollTop : 0, height = from ? from.scrollHeight : 0;
  put(fresh);
  const to = list(fresh);
  if (top && to) to.scrollTop = top + to.scrollHeight - height;
}
function askStop(chip, r, t) {
  if (chip.querySelector('.msg-confirm')) return;
  const stopBtn = chip.querySelector('.request-stop');
  const cancel = () => { row.remove(); stopBtn.hidden = false; stopBtn.focus(); catchUp(); };
  const question = r.state === 'working' ? 'Stop Claude? Changes it already made stay.' : 'Cancel this request?';
  const yes = h('button', { type: 'button', class: 'danger', onclick: async () => {
    try { await api(`/api/p/${S.project}/comments/${t.id}/stop`, {}); say(r.state === 'working' ? 'Claude stopped' : 'Request cancelled'); }
    catch (e) { say(e.message, true); }   // finished meanwhile (409): the refresh shows how
    await refreshReview(true);
  } }, 'Stop');
  // msg-confirm: the detail panel waits with its redraws while it is open (busyTyping)
  const row = h('div', { class: 'msg-confirm request-confirm', role: 'group', 'aria-label': question,
    onkeydown: (ev) => { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); cancel(); } } },
    h('span', {}, question), yes, h('button', { type: 'button', class: 'quiet', onclick: cancel }, 'Cancel'));
  stopBtn.hidden = true;
  chip.append(row);
  yes.focus();
}
// the threads without their requests' steps: equal when a poll brought only new steps
function withoutSteps(threads) {
  return (threads || []).map((t) => {
    if (!t.request) return t;
    const { step, step_time, ...request } = t.request;
    return { ...t, request };
  });
}
// thread t's request chips drawn again in place
function updateChips(t) {
  for (const chip of document.querySelectorAll(`.thread[data-thread="${t.id}"] > .request-chip`)) {
    const fresh = requestChip(t.request, t), asking = chip.querySelector('.request-confirm');
    if (!asking) { swapKeepingScroll(chip, fresh, (el) => chip.replaceWith(el)); continue; }
    // Stop being confirmed: only Details, the step and the activity change, the question stays (and its focus)
    const details = chip.querySelector('.request-details'), toggle = fresh.querySelector('.request-details');
    if (details && toggle) details.replaceWith(toggle);
    for (const part of ['.request-step', '.request-activity']) {
      const old = chip.querySelector(part), now = fresh.querySelector(part);
      swapKeepingScroll(old, now, (el) => { if (old) old.remove(); if (el) chip.insertBefore(el, asking); });
    }
  }
}
// how long ago an ISO time was: "12 s ago", "3 min ago", "1 h 5 min ago"
function ago(iso) {
  const s = Math.max(0, Math.round((Date.now() - new Date(iso)) / 1000));
  if (isNaN(s)) return '';
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return `${Math.floor(s / 3600)} h ${Math.floor(s / 60) % 60} min ago`;
}

// The angles of one unit. For a plan node with goal data `gnode`, each proposal is matched
// to its angle in the goal data's rounds (by `ref` or desk id) for its round, rank and how it
// serves the takeaway; the current round comes first, ranked, then angles the
// reviewers added, then the earlier rounds.
function anglesView(unit, gnode) {
  const record = S.angles[unit] || { proposals: [], choice: null };
  const box = h('div', { class: 'angles' }, h('h3', {}, 'Angles'));
  // a choice (or an edit of the chosen angle) on a plan node goes into its goal data too: the plan is read again
  const call = (action, body) => act(`angles/${encodeURIComponent(unit)}/${action}`, body,
    unit.startsWith('plan:') && action !== 'propose' ? reloadPlan : null);
  const rounds = (gnode && gnode.rounds) || [];
  const treeAngles = rounds.flatMap((r) => r.angles);
  const infoOf = (p) => treeAngles.find((a) => (p.ref && a.id === p.ref) || (a.desk_id && a.desk_id === p.id)) || {};
  const items = record.proposals.map((p) => {
    const info = infoOf(p);
    return { p, info, round: p.round || info.round || null, rank: p.rank || info.rank || null };
  });
  const numbered = items.filter((x) => x.round);
  const current = numbered.length ? Math.max(...numbered.map((x) => x.round))
    : (rounds.length ? rounds[rounds.length - 1].round : null);
  const byRank = (a, b) => (a.rank || 99) - (b.rank || 99);

  const angleRow = (x) => {
    const p = x.p;
    const chosen = record.choice && record.choice.proposal === p.id;
    const row = h('div', { class: 'angle' + (chosen ? ' chosen' : ''), dataset: { angle: p.id, ref: p.ref || '', rank: x.rank || '' } });
    const show = () => {
      row.textContent = '';
      row.append(...[
        h('label', { class: 'angle-pick' },
          h('input', { type: 'radio', name: 'angle-' + unit, checked: chosen, onchange: () => call('choose', { id: p.id }) }),
          x.rank ? h('span', { class: 'rank', title: `rank ${x.rank} in round ${x.round}` }, '#' + x.rank) : null,
          h('span', { class: 'angle-statement' }, p.statement)),
        p.outline ? h('pre', { class: 'outline' }, p.outline) : null,
        x.info.serves_takeaway ? h('div', { class: 'meta small serves' }, 'Serves the takeaway: ' + x.info.serves_takeaway) : null,
        h('div', { class: 'meta muted small' }, (p.ref ? p.ref + ' · ' : '') + `proposed by ${p.author} · ${when(p.created)}` +
          (p.edited_by ? ` · edited by ${p.edited_by}` : ''),
          ' ', h('button', { type: 'button', class: 'link', onclick: edit }, 'Edit')),
        chosen ? h('div', { class: 'meta small ok-text' }, `Chosen by ${record.choice.author} · ${when(record.choice.time)}`) : null,
      ].filter(Boolean));
    };
    const edit = () => {
      const statement = h('input', { type: 'text', value: p.statement, 'aria-label': 'Angle statement' });
      const outline = h('textarea', { rows: 3, 'aria-label': 'Outline' }, p.outline || '');
      row.textContent = '';
      row.append(h('form', { class: 'composer', onsubmit: (ev) => { ev.preventDefault(); call('edit', { id: p.id, statement: statement.value, outline: outline.value }); } },
        statement, outline, h('div', { class: 'buttons' }, h('button', { type: 'submit' }, 'Save angle'),
          h('button', { type: 'button', class: 'quiet', onclick: () => drawDetail(true) }, 'Cancel'))));
      statement.focus();
    };
    show();
    return row;
  };

  if (!record.proposals.length) {
    const last = rounds[rounds.length - 1];
    if (last && last.angles.length) {
      box.append(h('p', { class: 'muted small' }, `Round ${last.round} is only in the goal data: it was not posted to the desk, so it cannot be chosen here.`));
      for (const a of last.angles) {
        box.append(h('div', { class: 'angle tree-only' }, h('div', {}, h('span', { class: 'rank' }, '#' + (a.rank || '?')), ' ',
          h('span', { class: 'angle-statement' }, `${a.label}: ${a.summary}`)),
          a.serves_takeaway ? h('div', { class: 'meta small serves' }, 'Serves the takeaway: ' + a.serves_takeaway) : null));
      }
    } else {
      box.append(h('p', { class: 'muted small' }, 'No angle proposed yet. An angle is one line on how this unit will present its point.'));
    }
  }
  if (current) {
    const r = rounds.find((x) => x.round === current);
    box.append(h('p', { class: 'meta round-head' }, `Round ${current}`,
      r && r.kind ? ` · ${r.kind === 'variants' ? 'variants' + (r.base ? ' of ' + r.base : '') : 'explore'}` : '',
      r && r.feedback ? h('span', { class: 'muted' }, ` · asked: “${r.feedback}”`) : null));
  }
  for (const x of items.filter((y) => y.round === current && current).sort(byRank)) box.append(angleRow(x));
  for (const x of items.filter((y) => !y.round)) box.append(angleRow(x));
  const earlier = items.filter((y) => y.round && y.round !== current);
  if (earlier.length) {
    const open = earlier.some((x) => record.choice && record.choice.proposal === x.p.id);
    const det = h('details', { class: 'earlier', open }, h('summary', {}, `Earlier rounds (${earlier.length} angle${earlier.length > 1 ? 's' : ''})`));
    for (const r of [...new Set(earlier.map((x) => x.round))].sort((a, b) => b - a)) {
      det.append(h('p', { class: 'meta muted' }, `Round ${r}`));
      for (const x of earlier.filter((y) => y.round === r).sort(byRank)) det.append(angleRow(x));
    }
    box.append(det);
  }
  if (record.choice) {
    box.append(h('button', { type: 'button', class: 'link small', onclick: () => call('choose', { id: null }) }, 'Clear the choice'));
  }
  box.append(h('p', { class: 'muted small' }, 'To add an angle of your own, write it in the node\'s comment box and press Add as angle.'));
  if (gnode) box.append(h('p', { class: 'muted small' }, 'To ask for variants or a new set, comment on this node (“like r1a but …”); the workflow reads choices and comments when it resumes.'));
  return box;
}

// ---- data -------------------------------------------------------------------
// The angles and the build's status, and (comments, unless false: htmx polls the list itself)
// the comments list; a change of the threads is drawn by onThreads (desk:threads).
async function refreshReview(force, comments = true) {
  if (!S.project) return;
  const [angles, status] = await Promise.all([api(`/api/p/${S.project}/angles`), api(`/api/p/${S.project}/status`),
    comments ? reloadComments() : null]);
  const changed = JSON.stringify(angles) !== JSON.stringify(S.angles);
  S.angles = angles; S.repo = status.repo;
  const watched = B.watch;          // a build this page saw running reloads the page itself (buildDone)
  if (!B.reloading) showBuild(status.compile);
  const fromBuild = status.compile && status.compile.build && status.compile.build.bundle === status.bundle;
  if (status.bundle !== S.manifest.bundle_id && !(fromBuild && watched)) newBundle(status.bundle);
  updateStale();
  if (changed || force) { drawList(); drawDetail(force); }
  else if (detailBehind) drawDetail();   // a redraw skipped while typing, with angles that did not change since
  if (statusMarks) statusMarks.update();   // status marks: a new plan after a republish
  if (activity.open.size) await refreshActivity();   // the Details open, each a fetch
}

async function loadProject(id) {
  storePlace();                     // the place in the project being left
  S.project = id; placed = false;
  // the server renders this project's comments in the page next time (server.py index)
  document.cookie = `rd_project=${encodeURIComponent(id)}; path=/; max-age=31536000; SameSite=Strict`;
  S.docs.clear(); S.selected = null; S.planCheck = null; S.planStamp = undefined; S.planFiles = undefined;
  clearEditor();
  const loading = say('Loading…');   // cleared at the end unless the reviewer was told something meanwhile (a save)
  await Promise.all([fetchBundle(id), loadSettings(id)]);
  try { S.collapsed = new Set(JSON.parse(localStorage.getItem('rd-collapsed-' + id) || 'null') || defaultCollapsed()); }
  catch (e) { S.collapsed = new Set(defaultCollapsed()); }
  await refreshReview(true);
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('rd-place-' + id) || 'null'); } catch (e) { /* private mode */ }
  // a thread named in the URL (?thread=, rendered in the page by the server) is the one selected
  const named = urlThread;
  urlThread = null;   // the page's first project only
  if (named && S.threads.some((t) => t.id === named)) saved = { ...(saved || {}), sel: { kind: 'thread', id: named } };
  await putPlace(saved || {});
  unsay(loading);
}

async function loadPdf(place) {
  pdf.highlight([]);
  const pages = await pdf.load(`/api/p/${S.project}/pdf?b=${encodeURIComponent(S.manifest.bundle_id)}`);
  pdf.restore(place && place.page > pages ? { ...place, page: pages } : place);   // a shorter PDF: its last page
  $('page-count').textContent = pages;
  $('page').max = pages;
  updatePins();
}

// The bundle's manifest, plan, hitl and SyncTeX index.
async function fetchBundle(id) {
  const [info, plan, hitl, sync, syncLines, labels] = await Promise.all([
    api(`/api/p/${id}/manifest`), api(`/api/p/${id}/plan`), api(`/api/p/${id}/hitl`),
    api(`/api/p/${id}/synctex`), api(`/api/p/${id}/synctex/lines`),   // the server's forward lookups (sync.js)
    api(`/api/p/${id}/labels`).catch(() => null)]);   // a server without labels: no label has a place
  S.manifest = info.manifest; S.repo = info.repo; S.plan = plan; S.hitl = hitl; S.sync = new SyncIndex(sync, syncLines);
  S.labels = new LabelIndex(labels);
  S.files = new Set(S.manifest.source.files.map((f) => f.path));
  if (groundingMarks) groundingMarks.load(id).catch((e) => say(e.message, true));   // grounding
  refreshPlanCheck();               // plan markers
  drawFiles();
  const src = S.manifest.source;
  $('bundle-info').classList.remove('warn-text');
  // the build facts are in the settings panel (gear); the header keeps only the compile level
  const b = S.manifest.build;
  const level = b && b.level && b.level !== 'normal' ? b.level : null;   // compile level (bundle.LEVELS)
  $('bundle-facts').replaceChildren(...[
    `PDF built ${when(S.manifest.created)}` +
      (src.commit ? ` from ${src.commit.slice(0, 8)}${src.dirty ? '+' : ''}` : ''),
    S.manifest.pdf.pages ? `${S.manifest.pdf.pages} pages` +
      (b ? `, compiled${b.engine ? ' with ' + (ENGINE_NAMES[b.engine] || b.engine) : ''} in ${b.seconds} s` : '') +
      (b && b.passes ? ` (${b.passes} LaTeX pass${b.passes > 1 ? 'es' : ''})` : '') : null,
    S.manifest.synctex.available ? null : 'No SyncTeX data: links use page numbers',
    level ? `Compiled ${levelText(b)}; compile Full for the final PDF` : null].filter(Boolean).map((t) => h('span', { class: 'tip-line' }, t)));
  $('bundle-info').textContent = level ? levelText(b, true) : '';
  document.title = `${S.manifest.title} · Review desk`;
}

// ---- the reader's place ------------------------------------------------------------
// Open file, cursor and scroll, selection, tabs, list scroll and PDF place: kept
// across a Compile reload (reloadBundle) and, per project in localStorage, across
// a page reload (loadProject).
let placing = false, placed = false, placeTimer = 0;

function takePlace() {
  const ed = S.current ? { file: S.current, from: cm.getCursor('from'), to: cm.getCursor('to'), scroll: cm.getScrollInfo() } : {};
  return { ...ed, scroll: ed.scroll && { left: ed.scroll.left, top: ed.scroll.top }, sel: S.selected,
           sideTab: S.sideTab, list: $('list').scrollTop, pdf: pdf.place() };
}

// Order: file and line, then the selection (drawn only: its own jump would move
// the PDF), then the PDF place. Whatever no longer exists is skipped.
async function putPlace(p) {
  placing = true;
  try {
    if (p.file && S.files.has(p.file)) {
      await openFile(p.file);
      cm.setSelection(p.from, p.to, { scroll: false });
      if (p.scroll) cm.scrollTo(p.scroll.left, p.scroll.top);
    } else {
      clearEditor();
    }
    const sel = p.sel, ok = sel && { plan: () => !!S.plan.nodes[sel.id], hitl: () => S.hitl.items.some((i) => i.id === sel.id),
      thread: () => S.threads.some((t) => t.id === sel.id), source: () => true, pdf: () => true }[sel.kind];
    S.selected = ok && ok() ? sel : null;
    if (p.sideTab) S.sideTab = p.sideTab;
    render();
    $('list').scrollTop = p.list || 0;
    await loadPdf(p.pdf);
  } finally {
    placing = false; placed = true;
  }
}

function storePlace() {
  clearTimeout(placeTimer); placeTimer = 0;
  if (!S.project || !placed || placing || B.reloading) return;
  try { localStorage.setItem('rd-place-' + S.project, JSON.stringify(takePlace())); } catch (e) { /* private mode */ }
}

function keepPlace() { if (!placeTimer) placeTimer = setTimeout(storePlace, 400); }

// A new bundle of the same project (after Compile): reload everything in place.
async function reloadBundle() {
  if (B.reloading) return;
  B.reloading = true;
  try {
    const keep = takePlace();
    await fetchBundle(S.project);
    S.docs.clear(); S.current = null;
    await refreshReview(true);
    await putPlace(keep);
  } finally {
    B.reloading = false;
  }
}

// A bundle published from outside the page (`review-desk publish`, another reviewer's
// Compile): swapped in place like a Compile reload; with unsaved edits only a notice.
function newBundle(id) {
  if (B.reloading || B.watch || !S.manifest || id === S.manifest.bundle_id) return;
  if (dirtyFiles().length) {
    $('bundle-info').textContent = 'A newer PDF was published. Save your edits, then reload the page to see it.';
    $('bundle-info').classList.add('warn-text');
    return;
  }
  reloadBundle().then(() => say('A newer PDF was published; the PDF, the plan and the marks are up to date'))
    .catch((e) => say(e.message, true));
}

// live: every 4 s a cheap poll for a new bundle, for new grounding records
// (cited_papers/grounding.json, reread by the server when it changes), for a new
// HEAD of the source repository (the change bars are against it) and for source
// files changed on disk
// the plan sync icon beside the build's info icon (plansync.status, the /live field plan_sync; none
// without a plan_sync config): turning while a sync runs, a green tick when the last one went through,
// a warning when it failed; on hover what the last sync changed, or its error
function drawPlanSync(st) {
  const el = $('plan-sync');
  el.hidden = !st;
  if (!st) return;
  const lines = (label, list) => (list && list.length ? [`${label}:`, ...list.slice(0, 20).map((t) => '• ' + t)]
    .concat(list.length > 20 ? [`… and ${list.length - 20} more`] : []) : []);
  const last = st.finished ? `Last sync ${when(st.finished)}: ` + ((st.changes || []).length ? `${st.changes.length} change${st.changes.length > 1 ? 's' : ''}` : 'nothing to change') : '';
  const head = { running: 'Syncing with plan tree', ok: 'Plan tree in sync', error: 'Plan tree sync failed', never: 'Plan tree not synced yet' }[st.state] || 'Plan tree';
  const text = [head, st.state === 'error' && st.error ? st.error : '', last, ...lines('Changed', st.changes), ...lines('Skipped', st.skipped)]
    .filter(Boolean).join('\n');
  const key = st.state + text;
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  el.dataset.state = st.state;
  el.className = 'status-icon ' + st.state;
  el.innerHTML = st.state === 'ok' ? TICK : st.state === 'error' ? WARNING : SYNCING;
  el.title = text;
  el.setAttribute('aria-label', head);
}

async function pollLive() {
  if (!S.project || !S.manifest || B.reloading) return;
  const live = await api(`/api/p/${S.project}/live`);
  drawPlanSync(live.plan_sync);
  // the desk was updated since this page loaded: its new code (icons, fixes) only comes with a page reload
  if (S.page === undefined) S.page = live.page;
  else if (live.page !== S.page) {
    $('bundle-info').textContent = 'The desk was updated. Reload the page to use the new version.';
    $('bundle-info').classList.add('warn-text');
  }
  if (live.bundle !== S.manifest.bundle_id) newBundle(live.bundle);
  else if (groundingMarks && live.grounding !== groundingMarks.stamp) await groundingMarks.load(S.project);
  // HEAD moved (a commit made outside the desk): the change bars are against the new HEAD
  if (live.head !== undefined && S.head !== undefined && live.head !== S.head && diffDesk) diffDesk.reset();
  S.head = live.head;
  // a plan file or goal data changed on disk (a node added, a status set outside the desk): the plan read
  // again (the server's plan is the one on disk now), so its nodes and their marks show without a build
  if (S.planFiles !== undefined && live.plan !== S.planFiles && live.bundle === S.manifest.bundle_id) refreshPlan();
  S.planFiles = live.plan;
  // plan markers: a source file or a plan file changed on disk (open in the editor or not): check again
  const planStamp = JSON.stringify([live.plan, live.files]);
  if (S.planStamp !== undefined && planStamp !== S.planStamp) refreshPlanCheck();
  S.planStamp = planStamp;
  // a loaded file changed on disk: show the disk's text (syncFromDisk)
  if (!B.reloading) for (const path of [...S.docs.keys()]) await syncFromDisk(path, (live.files || {})[path]);
}

// ---- compile -------------------------------------------------------------------
// The server runs `publish` (of the working tree, saves included) in the background, one build at a time.
const B = { info: null, at: 0, watch: null, poll: null, tick: null, reloading: false };

function runningBuild() {
  const info = B.info || {};
  if (info.build && info.build.state === 'running') return info.build;
  return info.other || null;
}

function secondsSince(build) { return Math.round(build.elapsed + (performance.now() - B.at) / 1000); }

// compile level (bundle.LEVELS): per viewer, default normal
function compileLevel() {
  let v = null;
  try { v = localStorage.getItem('rd-compile-level'); } catch (e) { /* private mode */ }
  const opt = v && [...$('compile-level').options].find((o) => o.value === v && !o.hidden && !o.disabled);
  return opt ? v : 'normal';
}
// what a build at a level other than Full holds: a build status or manifest.build (its `part`,
// once built), or a running build; '' for a full build (a build that ran as a full one too). An
// alone build that ran as a part build (`part_build`, bundle.run_build) holds the edited part only
function levelText(b, short) {
  if (b.full_build) return '';
  const level = b.part_build ? 'part' : b.level;
  if (level === 'part') return short || !b.part ? 'edited part only' : `only ${b.part}`;
  if (level === 'alone') return short || !b.part ? 'edited part alone, a preview' : `preview of ${b.part} alone`;
  return '';
}

// the level a build was asked for, as its fallback says it (bundle.LEVEL_NAMES)
const LEVEL_NAMES = { part: 'edited part only', alone: 'edited part alone' };
function insteadOf(b) { return LEVEL_NAMES[b.level] || 'edited part only'; }

function drawBuild() {
  const info = B.info || {}, btn = $('compile'), st = $('build-status');
  btn.hidden = !info.can_build;
  const run = runningBuild(), b = info.build;
  $('compile-level-label').hidden = !info.can_build;
  if ($('compile-level').value !== compileLevel()) $('compile-level').value = compileLevel();
  btn.textContent = run ? 'Compiling…' : 'Compile';
  btn.setAttribute('aria-busy', run ? 'true' : 'false');
  st.className = 'link small';
  let text = '';
  if (run && run.project !== S.project) {
    text = `Another build is running (${run.project}, started by ${run.user}, ${secondsSince(run)} s)`;
    st.classList.add('running');
  } else if (run && run.full_build) {   // a part build that runs as a full one (the reason on hover)
    text = `Full compile instead · ${secondsSince(run)} s · started by ${run.user}`;
    st.classList.add('running');
  } else if (run) {
    text = `Compiling${levelText(run) ? ' · ' + levelText(run) : ''} · ${secondsSince(run)} s · started by ${run.user}`;
    st.classList.add('running');
  } else if (b && b.state === 'ok') {
    const n = (b.latex_errors || []).length;
    text = (b.full_build ? 'Compiled (full)' : `Compiled${levelText(b) ? ' · ' + levelText(b) : ''}`) +
      ` in ${b.seconds} s by ${b.user}` + (n ? ` · ${n} LaTeX error${n > 1 ? 's' : ''}` : '') +
      // the build with the desk's marks failed, so this PDF was built without them (bundle.run_build)
      (b.marks_dropped ? ` · built without marks: the build with marks failed (${b.marks_dropped})` : '');
    if (n || b.marks_dropped) st.classList.add('failed');
  } else if (b && b.state === 'failed') {
    text = `Compile failed (started by ${b.user}) · show log`;
    st.classList.add('failed');
  } else if (b && b.state === 'interrupted') {
    text = 'Last build was interrupted';
  }
  const full = run ? run.project === S.project && run.full_build : b && b.state === 'ok' && b.full_build;
  const icon = full ? h('span', { class: 'full-icon', 'aria-hidden': 'true' }) : null;
  if (icon) icon.innerHTML = HOURGLASS;
  // a clean finished build: only an info icon, its text on hover (a click opens the log as before)
  const clean = !run && b && b.state === 'ok' && !(b.latex_errors || []).length && !b.marks_dropped;
  if (clean) {   // no text: the icon style of #stale, not a link; the hourglass beside it at the same height
    st.className = 'status-icon info';
    if (icon) icon.classList.add('status-icon');
  }
  st.replaceChildren(...(icon ? [icon] : []), ...(clean ? [] : [text]));
  if (clean) st.insertAdjacentHTML('beforeend', INFO);
  st.setAttribute('aria-label', text);
  const partInstead = !full && (run ? run.project === S.project && run.part_build : b && b.state === 'ok' && b.part_build);
  st.title = full ? `${clean ? text + '\n' : ''}Full compile instead of the ${insteadOf(run || b)}: ${full}. Click for the build log`
    : partInstead ? `${clean ? text + '\n' : ''}Edited part only instead of the part alone: ${partInstead}. Click for the build log`
    : clean ? `${text}\nClick for the build log` : levelText(run || b || {}) ? `${text}\nShow the build log` : 'Show the build log';
  st.hidden = !text;
  if (!$('build-dialog').open) return;
  drawBuildDialog();
}

function drawBuildDialog() {
  const b = runningBuild() || (B.info && B.info.build);
  if (!b) return;
  const state = { running: `running for ${secondsSince(b)} s`, ok: `finished in ${b.seconds} s`, failed: `failed after ${b.seconds} s`,
                  interrupted: 'interrupted' }[b.state] || b.state;
  $('build-title').textContent = `Build of ${b.project}${levelText(b) ? ', ' + levelText(b) : ''}`;
  $('build-summary').textContent = `Started by ${b.user} at ${when(b.started)}, ${state}` +
    (levelText(b) ? ' · not the final PDF' : '') +
    (b.full_build ? ` · full compile instead of the ${insteadOf(b)}: ${b.full_build}` : '') +
    (b.part_build && !b.full_build ? ` · edited part only instead of the part alone: ${b.part_build}` : '') +
    (b.state === 'failed' && b.message ? ` — ${b.message}` : '') + (b.bundle && b.state === 'ok' ? ` · bundle ${b.bundle}` : '') +
    (b.marks_dropped ? ` · built without marks: the build with marks failed (${b.marks_dropped}); its log is build-marked.log` : '');
  const errs = b.latex_errors || [];
  $('build-errors').replaceChildren(...(errs.length ? [h('h3', null, 'LaTeX errors'), h('ul', null, errs.map((e) => h('li', null, e)))] : []));
  const parts = [];
  if (b.latex_tail && b.latex_tail.length) parts.push('— end of the LaTeX log —\n' + b.latex_tail.join('\n'));
  if (b.log_tail && b.log_tail.length) parts.push('— publish —\n' + b.log_tail.join('\n'));
  $('build-log').textContent = parts.join('\n\n') || (b.state === 'running' ? 'The log is shown when the build ends.' : '');
}

async function pollBuild() {
  if (!S.project) return;
  try { showBuild(await api(`/api/p/${S.project}/compile`)); } catch (e) { /* next round */ }
}

function showBuild(info) {
  if (!info) return;
  B.info = info; B.at = performance.now();
  const run = runningBuild();
  if (run && run.project === S.project) B.watch = run.id;
  if (run) {
    if (!B.poll) B.poll = setInterval(pollBuild, TIMING.buildPoll);
    if (!B.tick) B.tick = setInterval(drawBuild, 1000);
  } else {
    clearInterval(B.poll); clearInterval(B.tick); B.poll = B.tick = null;
  }
  drawBuild();
  const b = info.build;
  if (b && B.watch === b.id && b.state !== 'running') {
    B.watch = null;
    buildDone(b).catch((e) => say(e.message, true));
  }
}

async function buildDone(b) {
  if (b.state !== 'ok') { say(`Compile failed: ${b.message || 'see the log'}`, true); return; }
  if (S.manifest && b.bundle === S.manifest.bundle_id) return;
  if (dirtyFiles().length) {
    $('bundle-info').textContent = 'A new PDF was compiled. Save your edits, then reload the page to see it.';
    $('bundle-info').classList.add('warn-text');
    return;
  }
  await reloadBundle();
  say(`Compiled in ${b.seconds} s; the PDF and the plan are up to date`);
}

async function compile() {
  if (dirtyFiles().length && !confirm('Unsaved edits are not part of the build: it compiles what was saved. Compile anyway?')) return;
  try {
    const out = await api(`/api/p/${S.project}/compile`, { level: compileLevel() });
    showBuild(out);
    if (!out.started) {
      const run = runningBuild();
      say(run ? `A build is already running, started by ${run.user}` : 'A build is already running');
    }
  } catch (e) {
    say(`Compile: ${e.message}`, true);
  }
}

function defaultCollapsed() {
  // Open the first two levels; deeper nodes start closed.
  const out = [];
  const walk = (id, depth) => {
    const n = S.plan.nodes[id];
    if (!n) return;
    if (depth >= 2 && n.children.length) out.push(id);
    n.children.forEach((kid) => walk(kid, depth + 1));
  };
  S.plan.roots.forEach((root) => walk(root, 0));
  return out;
}

// ---- layout: panes, the detail panel, the file explorer -------------------------
// The detail panel (selection, comments, angles) lives in the side panel; when
// that is hidden it moves under the plan tree; when both are hidden, a selection
// that needs it reopens the side panel.
function placeDetail() {
  const host = layout.isShown('side') || !layout.isShown('plan') ? $('side') : $('left');
  if ($('detail').parentElement !== host) host.append($('split-detail'), $('detail'));
}

function ensureDetail() {
  if (layout && !layout.isShown('side') && !layout.isShown('plan')) layout.show('side');
}

// The project's source files (from the published bundle) as a folder tree of
// <details> (a fold keeps its state across redraws); a click opens the file, and
// the open file is marked.
const closedDirs = new Set();

function drawFiles() {
  const box = $('file-tree');
  if (!layout || !layout.isShown('files')) return;      // drawn when the pane is shown
  const root = { dirs: new Map(), files: [] };
  for (const path of [...S.files].sort()) {
    let node = root;
    for (const dir of path.split('/').slice(0, -1)) {
      if (!node.dirs.has(dir)) node.dirs.set(dir, { dirs: new Map(), files: [] });
      node = node.dirs.get(dir);
    }
    node.files.push(path);
  }
  const walk = (node, prefix, depth) => {
    const ul = h('ul', {}), pad = `padding-left:${6 + depth * 14}px`;
    for (const [name, kid] of [...node.dirs].sort((a, b) => a[0].localeCompare(b[0]))) {
      const key = prefix + name + '/';
      const fold = h('details', { open: !closedDirs.has(key),
        ontoggle: () => { if (fold.open) closedDirs.delete(key); else closedDirs.add(key); } },
        h('summary', { class: 'tree-row tree-dir', dataset: { dir: key }, style: pad },
          h('span', { class: 'twist', 'aria-hidden': 'true' }), name + '/'),
        walk(kid, key, depth + 1));
      ul.append(h('li', {}, fold));
    }
    for (const path of node.files) {
      const built = S.sync.has(path);
      ul.append(h('li', {}, h('button', { type: 'button', class: 'tree-row tree-file' + (built ? '' : ' no-output'),
        dataset: { path }, style: pad, title: path + (built ? '' : ' (nothing of it in the PDF)'),
        onclick: () => openFile(path).catch((e) => say(e.message, true)) },
        h('span', { class: 'twist', 'aria-hidden': 'true' }), path.slice(prefix.length))));
    }
    return ul;
  };
  box.replaceChildren(S.files.size ? walk(root, '', 0) : h('p', { class: 'muted pad' }, 'No source files in this bundle.'));
  markFile();
}

// mark the open file in the explorer
function markFile() {
  for (const b of $('file-tree').querySelectorAll('.tree-file')) {
    const current = b.dataset.path === S.current;
    b.classList.toggle('current', current);
    if (current) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
  }
}

// ---- settings: the gear's panel ------------------------------------------------
// The reviewer's default model, kept on the server (the same in every browser): the ✨
// "Ask Claude" button and any request without a mention ask it (store.py).
const modelName = (m) => (m ? m[0].toUpperCase() + m.slice(1) : 'Claude\'s default model');

async function loadSettings(id) {
  const out = await api(`/api/p/${id}/settings`);
  S.defaultModel = out.default_model; S.models = out.models;
  S.engine = out.engine; S.engines = out.engines || [];   // the project's LaTeX engine; null: no build
  drawSettings();
}

const ENGINE_NAMES = { pdflatex: 'pdfLaTeX', xelatex: 'XeLaTeX', lualatex: 'LuaLaTeX' };

function drawSettings() {
  $('default-model-info').innerHTML = INFO;   // its note is the icon's hover
  const sel = $('default-model');
  sel.replaceChildren(h('option', { value: 'default' }, 'default'),
    ...S.models.map((m) => h('option', { value: m }, m)));
  sel.value = S.defaultModel || 'default';
  // the LaTeX engine; the Edited part levels need LuaLaTeX (bundle.run_build), compileLevel skips hidden ones
  $('engine-info').innerHTML = INFO;
  $('engine-label').hidden = !S.engine;
  $('engine').replaceChildren(...S.engines.map((e) => h('option', { value: e }, ENGINE_NAMES[e] || e)));
  $('engine').value = S.engine || '';
  for (const o of $('compile-level').options) o.hidden = o.value !== 'normal' && S.engine !== 'lualatex';
  $('compile-level').value = compileLevel();
  $('user-name').textContent = S.user ? S.user.name : '';
}

// a popover dialog: opens under the gear, focus moves in; Esc or a click outside closes it
// (native popover), and focus goes back to the gear. Focus moves in by the Theme select's
// autofocus (index.html), which the popover's own show step focuses as it opens; the toggle
// event comes a task later, so focusing there left a moment with the panel open and focus out.
function wireSettings() {
  const panel = $('settings'), gear = $('settings-btn');
  panel.addEventListener('beforetoggle', (ev) => {
    gear.setAttribute('aria-expanded', String(ev.newState === 'open'));
    if (ev.newState !== 'open') return;
    const r = gear.getBoundingClientRect();
    panel.style.top = `${r.bottom + 4}px`;
    panel.style.right = `${Math.max(4, document.documentElement.clientWidth - r.right)}px`;
  });
  panel.addEventListener('toggle', (ev) => {
    if (ev.newState !== 'open' && (!document.activeElement || document.activeElement === document.body || panel.contains(document.activeElement))) gear.focus();
  });
  $('default-model').addEventListener('change', async (ev) => {
    const was = S.defaultModel;
    try {
      const out = await api(`/api/p/${S.project}/settings`, { default_model: ev.target.value });
      S.defaultModel = out.default_model;
      say(`Claude's default model: ${modelName(S.defaultModel)}`);
    } catch (e) { S.defaultModel = was; say(e.message, true); }
    drawSettings();
  });
  // the project's engine, for every viewer's next compile (compile.Builds.set_engine; 409 while a build runs)
  $('engine').addEventListener('change', async (ev) => {
    try {
      S.engine = (await api(`/api/p/${S.project}/engine`, { engine: ev.target.value })).engine;
      say(`LaTeX engine: ${ENGINE_NAMES[S.engine]}, from the next compile`);
    } catch (e) { say(e.message, true); }
    drawSettings();
  });
}

// ---- wiring -----------------------------------------------------------------
// The comments pane's htmx requests and answers (see "the comments pane" above).
const kept = { open: new Set(), chips: new Set(), scroll: new Map(), focus: null };   // what a swap must not undo
// after a swap, in the same task (before the page is drawn): the confirmations and Details open again, a
// Details list scrolled as it was (the steps in view stay in place), the focus back in a confirmation
function restoreUi() {
  for (const d of document.querySelectorAll('details.confirm[id]')) if (kept.open.has(d.id) && !d.open) d.open = true;
  for (const chip of document.querySelectorAll('.request-chip[data-chip]')) {
    openChip(chip, kept.chips.has(chip.dataset.chip));
    const list = chip.querySelector('.request-activity'), was = kept.scroll.get(chip.dataset.chip);
    if (list && was && was[0]) list.scrollTop = was[0] + list.scrollHeight - was[1];
  }
  kept.scroll.clear();
  if (kept.focus) {
    const box = document.getElementById(kept.focus[0]), b = box && box.open && box.querySelector(kept.focus[1]);
    if (b) b.focus();
    kept.focus = null;
  }
}
function wireComments() {
  document.addEventListener('desk:threads', (ev) => onThreads(ev.detail.was));
  document.addEventListener('htmx:configRequest', (ev) => {
    const elt = ev.detail.elt, p = ev.detail.parameters;
    // a fragment polled again: the server answers 304, and nothing is swapped, when it did not change
    if (ev.detail.verb === 'get' && elt.dataset && elt.dataset.etag) ev.detail.headers['If-None-Match'] = `"${elt.dataset.etag}"`;
    // a source anchor as sent: edited in the editor since it was taken? (sentAnchor; the server refuses one that was)
    if (p.anchor) { try { p.anchor = JSON.stringify(sentAnchor(JSON.parse(p.anchor))); } catch (e) { /* not JSON: the server says so */ } }
  });
  // the polls wait while the page is hidden; it refreshes when shown again (visibilitychange)
  document.addEventListener('htmx:beforeRequest', (ev) => {
    if ((document.hidden || !S.user) && ev.detail.elt.dataset && ev.detail.elt.dataset.poll) ev.preventDefault();
  });
  document.addEventListener('htmx:responseError', (ev) => {
    const xhr = ev.detail.xhr;
    let data = null;
    try { data = JSON.parse(xhr.responseText); } catch (e) { /* not JSON */ }
    if (xhr.status === 401) { showLogin(); return; }
    if (xhr.status === 409 && data && data.gone) refreshReview(true).catch(() => {});   // deleted elsewhere
    say((data && data.error) || xhr.statusText || `Request failed (${xhr.status})`, true);
  });
  document.addEventListener('htmx:sendError', () => say('No answer from the server', true));
  // the server's events (HX-Trigger, server.py ui): a thread selected (posted), a draft made, a reply sent, a message
  const selected = (id) => { S.selected = id ? { kind: 'thread', id } : null; syncSelection(); updatePins(); keepPlace(); };
  document.addEventListener('desk-select', (ev) => selected(ev.detail.id));
  document.addEventListener('desk-draft', (ev) => { if (ev.detail.id) selected(ev.detail.id); });
  document.addEventListener('desk-reply-sent', (ev) => setReplyDraft(ev.detail.thread, ''));
  document.addEventListener('desk-say', (ev) => say(ev.detail.text));
  // what a swap must not undo: a confirmation open, a chip's Details open, its list's scroll, the focus in a confirmation
  const remember = (ev) => {
    const root = ev.detail.target;
    if (!root || !root.querySelectorAll) return;
    for (const list of root.querySelectorAll('.request-chip.open[data-chip] .request-activity')) {
      kept.scroll.set(list.closest('.request-chip').dataset.chip, [list.scrollTop, list.scrollHeight]);
    }
    const f = document.activeElement, box = f && root.contains(f) && f.closest('details.confirm[id]');
    if (box) kept.focus = [box.id, f.classList.contains('cancel') ? 'button.cancel' : 'button.danger'];
  };
  document.addEventListener('htmx:beforeSwap', remember);
  document.addEventListener('htmx:oobBeforeSwap', remember);
  document.addEventListener('htmx:afterSwap', restoreUi);
  document.addEventListener('htmx:oobAfterSwap', restoreUi);
  document.addEventListener('htmx:load', (ev) => {
    const root = ev.detail.elt;
    if (!root.querySelectorAll) return;
    // a reply box shows its unsent text again (kept per thread across a reload: replyStore)
    for (const box of root.querySelectorAll('textarea[data-reply-for]')) if (!box.value) box.value = replyStore()[box.dataset.replyFor] || '';
    if (root.id === 'comments-list' || root.querySelector('#threads-json')) readThreads();
  });
  // a confirmation: its question focused when it opens; Esc or Cancel closes it
  document.addEventListener('toggle', (ev) => {
    const d = ev.target;
    if (!d.matches || !d.matches('details.confirm[id]')) return;
    if (d.open) kept.open.add(d.id); else kept.open.delete(d.id);
  }, true);
  const closeConfirm = (d) => { d.open = false; d.querySelector('summary').focus(); };
  document.addEventListener('click', (ev) => {
    const t = ev.target;
    const ask = t.closest('details.confirm > summary');
    if (ask) {   // opened here, its question focused at once
      ev.preventDefault();
      const d = ask.parentElement;
      d.open = !d.open;
      if (d.open) { kept.open.add(d.id); d.querySelector('button.danger').focus(); } else kept.open.delete(d.id);
      return;
    }
    const cancel = t.closest('details.confirm button.cancel');
    if (cancel) { closeConfirm(cancel.closest('details')); return; }
    const yes = t.closest('details.confirm button.danger');   // answered: not opened again by the swap after it
    if (yes) kept.open.delete(yes.closest('details').id);
    const details = t.closest('.request-chip [data-activity]');
    if (details) { const chip = details.closest('.request-chip'); openChip(chip, !kept.chips.has(chip.dataset.chip)); details.focus(); return; }
    const go = t.closest('#detail a.go-anchor');
    if (go) {
      ev.preventDefault();
      const thread = S.threads.find((x) => x.id === go.dataset.go);
      if (thread) goAnchor(thread).catch((e) => say(e.message, true));
      return;
    }
    const row = t.closest('#comments-list .thread-row');
    if (row && !t.closest('.row-actions')) select({ kind: 'thread', id: row.dataset.id });
  });
  document.addEventListener('keydown', (ev) => {
    const t = ev.target;
    if (ev.key === 'Escape' && t.closest) {
      const d = t.closest('details.confirm[open]');
      if (d) { ev.preventDefault(); ev.stopPropagation(); closeConfirm(d); }
    }
    // Ctrl+Enter (Cmd+Enter) in a box of a server-rendered form sends it, as its button does; an empty box sends nothing
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey) && !ev.isComposing && t.matches('textarea') && t.form && t.form.hasAttribute('hx-post')) {
      ev.preventDefault();
      if (t.value.trim()) t.form.requestSubmit();
    }
  }, true);
  document.addEventListener('input', (ev) => {
    if (ev.target.matches('textarea[data-reply-for]')) setReplyDraft(ev.target.dataset.replyFor, ev.target.value);
  });
}
// a server-rendered request chip's Details (its last steps, in the chip): open or closed, and so it stays across polls
function openChip(chip, open) {
  if (open) kept.chips.add(chip.dataset.chip); else kept.chips.delete(chip.dataset.chip);
  chip.classList.toggle('open', open);
  const b = chip.querySelector('[data-activity]');
  if (b) { b.setAttribute('aria-expanded', String(open)); b.textContent = open ? 'Hide details' : 'Details'; }
}

function wire() {
  wireSettings();
  for (const b of document.querySelectorAll('.tabs button[data-tab]')) {
    b.addEventListener('click', () => {
      if (b.dataset.tab !== 'plan') S.sideTab = b.dataset.tab;
      drawList(); keepPlace();
    });
  }
  $('filter').addEventListener('input', drawList);
  // the comments list's filter and "open only" are the server's (sent with each htmx request)
  let filtering = 0;
  $('side-filter').addEventListener('input', () => {
    drawList();
    clearTimeout(filtering);
    if (S.sideTab === 'comments') filtering = setTimeout(() => reloadComments().catch(() => {}), 200);
  });
  $('open-only').addEventListener('change', () => { drawCommentMarks(); updatePins(); reloadComments().catch(() => {}); });
  // the Comments toggle: comment marks in the editor and pins in the PDF (a new comment's pin stays)
  try { S.commentsHidden = localStorage.getItem('rd-comments') === 'off'; } catch (e) { /* storage blocked: shown */ }
  $('comments-toggle').setAttribute('aria-pressed', String(!S.commentsHidden));
  $('comments-toggle').addEventListener('click', () => {
    S.commentsHidden = !S.commentsHidden;
    try { localStorage.setItem('rd-comments', S.commentsHidden ? 'off' : 'on'); } catch (e) { /* private mode */ }
    $('comments-toggle').setAttribute('aria-pressed', String(!S.commentsHidden));
    drawCommentMarks(); updatePins();
  });
  $('show-settled').addEventListener('change', drawList);
  $('project').addEventListener('change', () => {
    if (dirtyFiles().length && !confirm('There are unsaved edits. Switch project anyway?')) { $('project').value = S.project; return; }
    try { localStorage.setItem('rd-project', $('project').value); } catch (e) { /* private mode */ }
    loadProject($('project').value).catch((e) => say(e.message, true));
  });
  $('compile').addEventListener('click', () => {
    if (runningBuild()) { $('build-dialog').showModal(); drawBuildDialog(); } else compile();
  });
  $('build-status').addEventListener('click', () => { $('build-dialog').showModal(); drawBuildDialog(); });
  try {   // compile level, per viewer; the old Fast compile checkbox's key has no level now
    localStorage.removeItem('rd-fast-compile');
  } catch (e) { /* private mode */ }
  $('compile-level').value = compileLevel();
  $('compile-level').addEventListener('change', () => {
    try { localStorage.setItem('rd-compile-level', $('compile-level').value); } catch (e) { /* private mode */ }
  });
  $('build-close').addEventListener('click', () => $('build-dialog').close());
  // selection comment: the Comment buttons are gone; selecting text shows an icon (selcomment.js)
  $('zoom-in').addEventListener('click', () => pdf.zoom(1.2));
  $('zoom-out').addEventListener('click', () => pdf.zoom(1 / 1.2));
  $('zoom-fit').addEventListener('click', () => pdf.fit());
  $('page').addEventListener('change', () => showPage(Number($('page').value) || 1));
  $('pdf').addEventListener('scroll', keepPlace, { capture: true, passive: true });   // capture: also a scroller inside the pane
  $('list').addEventListener('scroll', keepPlace, { passive: true });
  cm.on('cursorActivity', keepPlace);
  cm.on('scroll', keepPlace);
  window.addEventListener('pagehide', storePlace);
  window.addEventListener('beforeunload', (ev) => { if (dirtyFiles().length) { ev.preventDefault(); ev.returnValue = ''; } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && S.project) refreshReview().catch(() => {}); });
  wireComments();
  // what held a redraw back ended (busyTyping): the redraw skipped meanwhile (catchUp)
  $('detail').addEventListener('compositionstart', () => { composing = true; });
  $('detail').addEventListener('compositionend', () => { composing = false; catchUp(); });
  $('detail').addEventListener('focusout', (ev) => {
    if (redrawing || $('detail').contains(ev.relatedTarget)) return;
    composing = false;
    catchUp();
  });
  // the angles and the build's status every 20 s; every 4 s while an @claude request is queued or being
  // worked on (TIMING); the comments list polls itself at the same pace (htmx, render.py comments_list)
  let lastRefresh = Date.now();
  setInterval(() => {
    if (document.hidden || !S.project || !S.user) return;
    const live = pollLive().catch(() => {});
    const pending = (S.threads || []).some((t) => t.request);
    if (!pending && Date.now() - lastRefresh < 5 * TIMING.poll) { live.then(() => { polls++; }); return; }
    lastRefresh = Date.now();
    Promise.all([live, refreshReview(false, false).catch(() => {})]).then(() => { polls++; });
  }, TIMING.poll);

  // the age of each step shown (requestChip) goes on between the polls
  setInterval(() => {
    for (const el of document.querySelectorAll('.request-step-ago[data-since]')) el.textContent = ago(el.dataset.since);
  }, 1000);

  // the divider between a list and the detail panel (the pair moves between panes, see placeDetail)
  const hbar = $('split-detail');
  hbar.addEventListener('pointerdown', (ev) => {
    let list = hbar.previousElementSibling;   // the list shown before it (the comments or the items to decide)
    while (list && list.hidden) list = list.previousElementSibling;
    const start = ev.clientY, height = list.getBoundingClientRect().height;
    hbar.setPointerCapture(ev.pointerId);
    const move = (e) => { list.style.flex = `0 0 ${Math.max(80, height + e.clientY - start)}px`; };
    const up = () => { hbar.removeEventListener('pointermove', move); hbar.removeEventListener('pointerup', up); };
    hbar.addEventListener('pointermove', move);
    hbar.addEventListener('pointerup', up);
  });
}

async function start() {
  $('user-name').textContent = S.user.name;
  const projects = await api('/api/projects');
  $('project').replaceChildren(...projects.map((p) => h('option', { value: p.id }, p.title)));
  if (!projects.length) { say('No project is published yet. Run: review-desk publish PROJECT', true); return; }
  let wanted = new URLSearchParams(location.search).get('project');
  try { wanted = wanted || localStorage.getItem('rd-project'); } catch (e) { /* private mode */ }
  const id = projects.some((p) => p.id === wanted) ? wanted : projects[0].id;
  $('project').value = id;
  try { localStorage.setItem('rd-project', id); } catch (e) { /* private mode */ }
  await loadProject(id);
}

let citeHover = null;   // the citation hover card
let diffDesk = null;   // diff gutter
let statusMarks = null;   // status marks
let groundingMarks = null;   // grounding
let commentMarks = null;     // comment highlights

async function boot() {
  makeEditor();
  pdf = new PdfView($('pdf'), {
    inverse: (where) => inverse(where).catch((e) => say(e.message, true)),
    // Alt+click: a comment on the word under the pointer; none where there is no text
    word: (where) => { if (where.onText) pdfWords(where, where); else say('No word there to comment on', true); },
    pin: (id) => select({ kind: 'thread', id }, { quiet: true }),
    page: (n) => { if (document.activeElement !== $('page')) $('page').value = n; },
  });
  // a plain click on the PDF away from a pin, link or mark: the selected comment's pin goes
  // back to its colour (grey when resolved); the thread stays open in the sidebar
  $('pdf').addEventListener('click', (ev) => {
    if (ev.target.closest('.pin, .change-bar, .status-mark, .gr-pdf, a, button')) return;
    const text = window.getSelection();
    if (text && !text.isCollapsed) return;
    if (S.selected && S.selected.kind === 'thread' && !S.pinIdle) { S.pinIdle = true; updatePins(); }
  });
  // the same in the editor: a click away from the comment marks idles the selected comment's highlight
  cm.getWrapperElement().addEventListener('click', (ev) => {
    if (ev.target.closest('.rd-cmt, .rd-cmt-icon') || cm.somethingSelected()) return;
    if (S.selected && S.selected.kind === 'thread' && !S.pinIdle) { S.pinIdle = true; updatePins(); }
  });
  layout = new Layout($('panes'), {
    change: ({ shown }) => {
      placeDetail();
      if (shown.includes('files')) drawFiles();
      window.reviewDesk.selComment.place();   // the selection icons go with their pane when it is hidden
    },
  });
  placeDetail();
  wire();
  // hitlBase(path): the selected hitl item's base revision when `path` is one of its places, else null
  S.listFresh = true;   // the comments list rendered in the page: used as it is when its project is loaded (reloadComments)
  window.reviewDesk = { S, pdf, cm, layout, openFile, save, refreshPlanCheck, hitlBase: hitl.baseFor,          // for the browser tests and for debugging
                        timing: TIMING, get polls() { return polls; } };
  // diff gutter: changes against the hitl item's base or HEAD, in the editor and the PDF (diff.js)
  // restored: a Discard rewrote the file on disk; the desk shows it as after a save (the
  // repo state, grounding) and a change on disk (the editor's text, comments, plan markers)
  diffDesk = new DiffDesk({ cm, pdf, S, api, say, places: (item) => hitl.places(item),
                            hitlBase: (path) => window.reviewDesk.hitlBase && window.reviewDesk.hitlBase(path),
                            hitlLines: (path) => hitl.baseLines(path),
                            restored: async (path, out) => {
                              S.repo = out.repo;
                              updateStale();
                              if (groundingMarks) groundingMarks.load(S.project).catch((e) => say(e.message, true));
                              await syncFromDisk(path, out.sha);
                            } });
  window.reviewDesk.diff = diffDesk;
  // status marks: the plan pane's status icons beside the text, in the editor gutter and the PDF margin
  statusMarks = new StatusMarks({ cm, pdf, S, curLineOf, placeOf, select: (sel) => select(sel),
    planMark: (n) => [STATUS_MARK[n.status] || '?', 'st-' + (n.status || 'none')],
    livePlace: planPlace, strayMarkers, createNode,   // plan markers: editor places on disk now; Create node
    statusMenu: (sel, el) => openStatusMenu(sel, el) });   // status edit
  window.reviewDesk.statusMarks = statusMarks;
  // selection comment: an icon above a selection in the editor or the PDF opens the composer
  window.reviewDesk.selComment = new SelComment({ cm, pdf, S, compose, pdfWords, shown: (id) => layout.isShown(id) });
  // grounding: citation verdict icons in the PDF and the editor (grounding.js)
  // redo: a Claude chat on exactly one \cite (a record's, or an unchecked one's: ground it, or
  // for a placeholder suggest citations), or the pending one, opened in the comments pane
  const openThread = (id) => { ensureDetail(); select({ kind: 'thread', id }, { stay: true }); };
  groundingMarks = new Grounding({ cm, pdf, S, api, curLineOf, openThread, bib: () => citeHover.entries(), delay: TIMING.hover,
    redo: async (body, what) => {
      const out = await act('grounding/redo', body);
      if (out) { openThread(out.thread.id); say(out.created ? `Asked Claude: ${what}` : `Already asked Claude: ${what}`); }
      return out;
    } });
  citeHover = new CiteHover({ pdf, S, api, delay: TIMING.hover });   // the citation hover card
  window.reviewDesk.citeHover = citeHover;
  // comment highlights: a source comment's text highlighted; hover shows the thread, a click opens it
  commentMarks = new CommentMarks({ cm, S, pdf, open: (id) => select({ kind: 'thread', id }, { stay: true }), delay: TIMING.hover });
  window.reviewDesk.commentMarks = commentMarks;
  window.reviewDesk.grounding = groundingMarks;
  const session = await api('/api/session');
  if (!session.user) { showLogin(); return; }
  S.user = session.user;
  await start();
}

boot().catch((e) => say(e.message, true));
