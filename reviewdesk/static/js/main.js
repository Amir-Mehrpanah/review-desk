// Review desk: the page. Plain ES modules: the server bundles them with esbuild when it is
// installed (reviewdesk/assets.py) and serves them one by one when it is not. The comments
// list, the plan tree, the items to decide and the detail panel are rendered by the server
// (reviewdesk/render.py, panes.py) and swapped in by htmx (see "the panes" below); this code
// keeps the editor, the PDF, their marks and pins, and small glue.
import { CiteHover } from './citehover.js';
import { SyncIndex, LabelIndex } from './sync.js';
import { PdfView } from './pdfview.js';
import { Layout } from './layout.js';
import { viewGet, viewSet, viewToggle, toggleOf, useProject, flushView, placeToServer, placeFromServer } from './viewstate.js';   // the viewer's state, kept by the server
import { h, setText, setHidden, setAttr } from './dom.js';
import { hitlPane } from './hitlpane.js';
import { DiffDesk } from './diff.js';         // diff gutter
import { StatusMarks } from './statusmarks.js';   // status marks
import { statusMenu } from './statusmarks.js';   // status edit
import { SelComment } from './selcomment.js';   // selection comment
import { Grounding } from './grounding.js';   // grounding
import { CommentMarks, isWorking } from './commentmarks.js';   // comment highlights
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

// The data the server embedded in the page (<script id="boot">: what the endpoints answer, server.py
// boot_script): used once for the project the page opened with, so the start fetches none of it.
let BOOT = null;
try { BOOT = JSON.parse(document.getElementById('boot').textContent); } catch (e) { /* none: fetched */ }
function embedded(project, key, path) {
  if (BOOT && BOOT.project === project && BOOT[key] !== undefined) {
    const data = BOOT[key]; delete BOOT[key];
    return Promise.resolve(data);
  }
  return api(path);
}

// The open file's text the page embedded (boot_script), once, for the project the page opened with
function embeddedFile(path) {
  const f = BOOT && BOOT.project === S.project && BOOT.file;
  if (!f || f.path !== path) return null;
  delete BOOT.file;
  return f;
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
  sideTab: viewGet('sideTab') === 'comments' ? 'comments' : 'hitl',   // the tab of the side panel (the page already shows the saved one)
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
    if (S.project) { setText($('user-name'), S.user.name); await refreshReview(true); } else await start();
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
  // the open file of the saved place came in the page: its text, cursor and scroll are in before the first paint
  const first = BOOT && BOOT.file, at = first && BOOT.view && BOOT.view.place;
  if (first) {
    cm.swapDoc(CM.Doc(first.text, 'stex'));
    cm.setOption('readOnly', false);
    try {
      if (at.cursor) cm.setSelection(at.cursor.from, at.cursor.to, { scroll: false });
      if (at.scroll) cm.scrollTo(at.scroll.left, at.scroll.top);
    } catch (e) { /* a place beyond the text */ }
  }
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
  // the page's zoom; kept per viewer by the server (viewstate.js). cm.refresh() remeasures the lines, so
  // marks, icons, gutters and popovers follow the new size.
  let fontPx = EDITOR_FONT.def;
  // the variable is on #editor, where the server renders it (viewhtml.py), and reaches .CodeMirror by inheritance
  const fontBox = wrap.parentElement;
  const setFont = (px) => {
    if (fontBox.style.getPropertyValue('--rd-editor-font') !== px + 'px') {
      if (wrap.clientWidth) place = topPlace();
      keepTop(() => fontBox.style.setProperty('--rd-editor-font', px + 'px'));
    }
    fontPx = px;
  };
  fontPx = Number(viewGet('editorFont')) || EDITOR_FONT.def;
  const saved = Math.min(EDITOR_FONT.max, Math.max(EDITOR_FONT.min, fontPx));
  fontPx = EDITOR_FONT.def;
  if (saved !== EDITOR_FONT.def) setFont(saved);   // already so in the page: no write
  // capture phase on the wrapper: CodeMirror's own wheel handler (on its scroller, inside)
  // never sees a Ctrl+wheel, so the text does not scroll while it grows
  wrap.addEventListener('wheel', (ev) => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault(); ev.stopPropagation();
    if (!ev.deltaY) return;
    const next = Math.min(EDITOR_FONT.max, Math.max(EDITOR_FONT.min, fontPx + (ev.deltaY < 0 ? EDITOR_FONT.step : -EDITOR_FONT.step)));
    if (next === fontPx) return;
    setFont(next);
    viewSet({ editorFont: fontPx }, { now: true });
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
// replaceText with the edit tracking suspended: the change is not an edit of the user's.
function replaceTextUntracked(entry, text) {
  entry.untracked = true;
  try { replaceText(entry.doc, text); } finally { entry.untracked = false; }
}
// The text the lists of operations `steps` make of `text` (each on the text the one before made), or
// null when one is out of range.
function applySteps(text, steps) {
  for (const ops of steps) {
    let out = '', at = 0;
    for (const [off, del, ins] of ops) {
      if (off < at || off + del > text.length) return null;
      out += text.slice(at, off) + ins; at = off + del;
    }
    text = out + text.slice(at);
  }
  return text;
}

// The exact edits since the text last saved or loaded (entry.saved), for the save: entry.steps is
// one [[offset, deleted, inserted]] per CodeMirror change, each on the text the one before made
// (UTF-16 offsets; the server converts and checks them). entry.shadow is the text after the last change.
function trackChanges(entry) {
  entry.doc.on('change', (doc, ch) => {
    if (entry.untracked) return;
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
// The editor's text is entry.saved (just loaded or saved): no edits. Never a whole-file edit.
function rebase(entry) {
  entry.shadow = entry.doc.getValue();
  entry.steps = [];
  entry.noChain = false;
}
// The editor shows `out.text` of a merge (the server's, `out.disk` the file's text now): its base is
// the disk's text and its edits the server's exact steps, checked here to make the editor's text from
// the disk's. Without them (no journal chain) the edits are unknown: entry.noChain, the save is a journal break.
function adoptMerge(entry, out) {
  const mine = entry.steps;
  entry.sha = out.sha; entry.saved = out.disk;
  replaceTextUntracked(entry, out.text);
  const text = entry.doc.getValue();
  entry.shadow = text;
  if (text === out.disk) { entry.steps = []; entry.noChain = false; }
  else if (out.disk === entry.base0) { entry.steps = mine; entry.noChain = false; }
  else if (out.steps && applySteps(out.disk, out.steps) === text) { entry.steps = out.steps; entry.noChain = false; }
  else { entry.steps = []; entry.noChain = true; }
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
    const base = entry.saved;
    const out = await api(`/api/p/${S.project}/file`, { path, text: mine, base, merge: true, steps: entry.steps });
    if (S.docs.get(path) !== entry || entry.saving || entry.doc.getValue() !== mine) return;   // typed meanwhile: the next poll merges
    entry.base0 = base;
    adoptMerge(entry, out);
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
  // the comments' places in the new text (the server maps them; a comment whose text was deleted is gone):
  // the list and the marks are asked after the disk's text, the marks again whatever the list's ETag says
  refreshReview().then(() => refreshMarks(true)).catch(() => {});
}

// Open a file in the editor, optionally at lines: at.line (and at.end) are lines of
// the editor's text; at.pub (and at.pubEnd) are lines of the published file
// (SyncTeX, plan, hitl), converted once the file is loaded.
// Returns the editor line placed at, true when opened without one, false on failure.
async function openFile(path, at = {}) {
  if (!S.files.has(path)) { say(`${path} is not among the project's source files`, true); return false; }
  await S.sync.ensureFile(path);
  // Opening a file shows the editor; at.keep (going to a plan, hitl or comment item)
  // loads it without changing the layout, so a hidden editor stays hidden.
  if (layout && !placing && !at.keep) layout.show('editor');
  let entry = S.docs.get(path);
  if (!entry) {
    const emb = embeddedFile(path);   // the page's own copy: no request at the start
    const data = emb || await api(`/api/p/${S.project}/file?path=${encodeURIComponent(path)}`);
    // the same text is already shown (a reload of the bundle, a second start-up pass, the page's own copy): keep its doc, no swap
    const shown = (S.current === path || !!emb) && cm.getDoc();
    const same = shown && shown.getValue() === data.text;
    const doc = same ? shown : CM.Doc(data.text, 'stex');
    entry = { doc, sha: data.sha, saved: data.text, dirty: false };
    trackChanges(entry);
    setPubLines(doc, data.line_map);
    if (!same) doc.clearHistory();
    S.docs.set(path, entry);
    refreshPlanCheck(false);          // plan markers: every file load (the editor marks only)
  }
  if (S.current !== path || cm.getDoc() !== entry.doc) {
    S.current = path;
    cm.swapDoc(entry.doc);
    cm.setOption('readOnly', false);
    $('file').textContent = path;
    drawCommentMarks();
    loadFileMarks(path);
    markFile();
    loadLabels({ file: path });   // that file's label places (for a line that holds only labels)
    storePlace(true);             // the file opened is a discrete change: posted at once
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
  if (cm.getOption('readOnly') && cm.getValue() === '' && !$('file').textContent) return;   // already empty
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
    const out = await api(`/api/p/${S.project}/file`, { path, text, base_sha: entry.sha, base: entry.saved, steps: entry.steps, ...(entry.noChain ? { break: true } : {}) });
    const conflicts = out.conflicts || [], editor = conflicts.length ? out.editor : out.text;
    // based: the editor's text is now an edit of the text written. Else it still is an edit of
    // the old base, which is kept, and the next /live poll merges it onto the disk (syncFromDisk)
    let based = true;
    markConflicts(entry, path, []);
    if (editor !== text) {   // merged with a change on disk: the editor shows it, with what was typed since the save began
      const now = entry.doc.getValue();
      // a conflict, or typed since: the old base and steps are kept, the next /live poll merges
      // (syncFromDisk, with the exact steps)
      if (now === text && !conflicts.length) replaceTextUntracked(entry, editor);
      else based = false;
    }
    if (based) {
      entry.sha = out.sha; entry.saved = out.text; entry.noChain = false;
      if (out.text === text) entry.steps = entry.steps.slice(sent);   // typed since: still exact edits of the text saved
      else { entry.shadow = entry.doc.getValue(); entry.steps = []; }   // the editor shows the text written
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

// the source comments of the open file: a yellow highlight (blue while Claude works on it) on their text (commentmarks.js)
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
// The plan tree and the items to decide are rendered by the server (panes.py plan_list,
// hitl_list) and swapped in by htmx, as the comments list is: the page's code shows the
// tab chosen, marks the selected row, folds the tree (the folds in a cookie the server reads)
// and opens the status menu of a status icon.
const STATUS_MARK = { done: '✓', live: '●', trial: '◐', stale: '✗', draft: '○', backlog: '◇', redo: '↻' };

let loadingComments = false;
let commentsSeen = null, commentsTag = null;   // the project whose comments list arrived once, and its ETag then
function openCount(list) { return list.filter((t) => t.status === 'open').length; }

// The tabs, the lists shown, their counts (the server's lists carry theirs: data-count) and the selected rows.
function drawList() {
  for (const b of document.querySelectorAll('.tabs button[data-tab]')) {
    const on = b.dataset.tab === 'plan' || b.dataset.tab === S.sideTab;
    b.classList.toggle('active', on);
    setAttr(b, 'aria-selected', String(on));
  }
  setHidden($('open-only-wrap'), S.sideTab !== 'comments');
  setHidden($('settled-wrap'), S.sideTab !== 'hitl');
  setHidden($('side-list'), S.sideTab !== 'hitl');
  setHidden($('comments-pane'), S.sideTab !== 'comments');
  const cl = $('comments-list');
  if (S.sideTab === 'comments' && cl && !cl.dataset.etag && !loadingComments) {   // the tab's list is fetched when first shown
    loadingComments = true;
    reloadLists(['comments-list']).catch(() => {}).finally(() => { loadingComments = false; });
  }
  const count = (id) => { const el = $(id); return el && el.dataset.project === S.project ? el.dataset.count || '' : ''; };
  setText($('count-plan'), count('plan-list'));
  setText($('count-hitl'), count('hitl-list'));
  const cl2 = $('comments-list');   // (the page's own count stays until the list is loaded)
  if (cl2 && cl2.dataset.etag && cl2.dataset.project === S.project) setText($('count-comments'), cl2.dataset.count || '');
  markRows();
}

// the selected rows scrolled into view; when the comments row is not there yet (the list arrives by ajax),
// it stays pending and the next markRows (after the list is swapped in) does it
let rowScrollPending = false;
function scrollSelectedRows(ask) {
  if (ask) rowScrollPending = !!S.selected;
  if (!rowScrollPending) return;
  const rows = document.querySelectorAll('#list .row.selected, #side-list .row.selected, #comments-list .row.selected');
  for (const row of rows) row.scrollIntoView({ block: 'nearest' });
  if (rows.length) rowScrollPending = false;
}

// the selected row of each list marked (the server marks it too, from the field pick or sel)
function markRows() {
  const sel = S.selected || {};
  for (const [list, kind] of [['plan-list', 'plan'], ['hitl-list', 'hitl'], ['comments-list', 'thread']]) {
    const el = $(list);
    if (el) for (const row of el.querySelectorAll('.row[data-id]')) row.classList.toggle('selected', sel.kind === kind && row.dataset.id === sel.id);
  }
  scrollSelectedRows(false);
}

// a fold of the plan tree: the nodes whose fold differs from the default (panes.py Plan.default_collapsed),
// kept per project in a cookie the server reads when it renders the tree
const foldCookie = () => 'rd_fold_' + String(S.project).replace(/[^A-Za-z0-9_-]/g, '_');
function toggleFold(id) {
  const got = document.cookie.match(new RegExp('(?:^|;\\s*)' + foldCookie() + '=([^;]*)'));
  const ids = new Set(got ? decodeURIComponent(got[1]).split(',').filter(Boolean) : []);
  if (ids.has(id)) ids.delete(id); else ids.add(id);
  document.cookie = `${foldCookie()}=${encodeURIComponent([...ids].join(','))}; path=/; max-age=31536000; SameSite=Strict`;
  refreshPane('plan-list');
}

// a server-rendered list (or a thread view) fetched again: a 304, and nothing swapped, when it did not change
function refreshPane(id) {
  const el = $(id);
  if (el && el.getAttribute('hx-get') && el.dataset.project === S.project) htmx.trigger(el, 'desk-refresh');
}

// ---- plan markers: paragraph changes (planmarks.py) ---------------------------------
// A paragraph's plan node is placed by the line `% plan: <node id>` above it. The server
// checks the files on disk (planmarks.check) when it renders the plan tree: paragraphs with
// no marker (listed under the node whose section holds them, with "Add node"), nodes whose
// marker was removed ("Remove node"), two nodes on one paragraph (shown, no fix), and markers
// naming no plan node ("Create node <id>", there and on the marker's gutter mark). The page
// fetches the same check (GET plancheck) for the editor marks: every node's place in lines
// of the files on disk now. The /live poll's stamp of the source and plan files runs both
// again when they change. Nothing is written without a click.
const EMPTY_CHECK = { unplanned: [], conflicts: [], removed: [], files: [], nodes: {}, shas: {}, order: {} };
// one check at a time: calls while one runs make one more run after it (the promise of that run)
let planCheckRun = null, planCheckAgain = null;
// list false: only the check (the plan tree is the page's own, or the files on disk did not change)
function refreshPlanCheck(list = true) {
  if (!S.project) return Promise.resolve();
  if (planCheckRun) return (planCheckAgain = planCheckAgain || planCheckRun.then(() => { planCheckAgain = null; return refreshPlanCheck(list); }));
  const project = S.project;
  // the check first, then the tree: the editor marks are in place once the tree shows a change
  // the places come per open file (the page's boot has the paragraph changes only)
  const files = [...new Set([...(S.current ? [S.current] : []), ...S.docs.keys(), ...(S.planExtra || [])])];
  const path = `/api/p/${project}/plancheck?` + (files.length ? files.map((f) => `file=${encodeURIComponent(f)}`).join('&') : 'file=');
  planCheckRun = (files.length ? api(path) : embedded(project, 'plancheck', path)).then((check) => {
    if (project !== S.project) return null;
    check.loaded = files;
    if (JSON.stringify(check) !== JSON.stringify(S.planCheck)) {
      S.planCheck = check;
      if (statusMarks) statusMarks.update();   // the editor's plan marks: the places on disk now
    }
    return list && $('plan-list') && $('plan-list').dataset.project === project
      ? htmx.ajax('GET', ui('plan'), { source: '#plan-list', target: '#plan-list', swap: 'outerHTML' }) : null;
  }).catch(() => {}).finally(() => { planCheckRun = null; });
  return planCheckRun;
}
// the plan read again (GET plan: the plan files on disk now) for the marks, after the /live poll's plan
// stamp changed or a change made here; the plan tree and a plan node's detail fetched again
function refreshPlan() {
  const project = S.project;
  refreshPane('plan-list');
  if (S.selected && S.selected.kind === 'plan') refreshDetail();
  return api(`/api/p/${project}/plan`).then((plan) => {
    if (project !== S.project) return;   // called only when the live plan stamp changed
    S.plan = plan;
    loadLabels({ keys: planLabelKeys(plan).join(',') });
    if (statusMarks) statusMarks.update();
  }).catch(() => {});
}
// a plan node's place: the check's (label, heading, marker or inherited: lines of the files on disk now, live)
// once the check is in, else the bundle's
function planPlace(n) {
  if (!n) return n;
  if (S.planCheck) {
    const live = S.planCheck.nodes[n.id];
    if (live) return { ...live, live: true };
    if (!n.source || (S.planCheck.loaded || []).includes(n.source.file)) return null;   // gone from a file checked
  }
  return n.source;
}
// a marker naming no plan node: "Create node <id>" (the check's parent; none: why not)
const strayMarkers = () => ((S.planCheck || EMPTY_CHECK).conflicts).filter((c) => c.reason === 'a marker naming no plan node');
// Create node from a marker's gutter mark (statusmarks.js): posted as the plan tree's button is (ui/plannode)
function createNode(c) {
  const entry = S.docs.get(c.file);
  if (entry && entry.dirty) { say(`${c.file} has unsaved edits: save them first, then create the node`, true); return; }
  htmx.ajax('POST', ui('plannode'), { source: '#sel-pick', swap: 'none',
    values: { action: 'create', file: c.file, line: c.line, node: c.nodes[0] } }).catch(() => {});
}
// after a change of the plan made here (desk-plan: a status, Add, Remove or Create node, a goal, an angle chosen):
// the manifest (a plan reread makes a new bundle) and the plan for the marks, the file with its new marker, the check
async function onPlanChanged(r) {
  const [info, plan] = await Promise.all([api(`/api/p/${S.project}/manifest`), api(`/api/p/${S.project}/plan`)]);
  S.manifest = info.manifest; S.repo = info.repo; S.plan = plan;
  if (r && r.file && r.sha) await syncFromDisk(r.file, r.sha);
  if (statusMarks) statusMarks.update();
  await refreshPlanCheck();
}

// ---- status edit: change a node's status from the page --------------------------------
// The plan tree's status icons, the detail panel's status chips and a right-click on a
// status mark (statusmarks.js) open a menu of statuses; the pick is posted (ui/status: the
// plans tool, with its roll-up, for a plan status {kind: 'plan'}; the node's goal data for
// its writing-loop status {kind: 'goal'}), whose answer is the plan tree and the detail as
// they now are. The server's lists: statusedit.PLAN_STATUSES, goaldata.STATUSES (panes.py GOAL_STATUS).
const PLAN_STATUSES = ['live', 'trial', 'done', 'stale', 'draft', 'backlog', 'redo'];
const GOAL_STATUS = {
  'goal-set': ['○', 'st-draft'], 'angles-proposed': ['?', 'st-trial'], 'variants-requested': ['?', 'st-trial'],
  'angle-chosen': ['◐', 'st-live'], 'plan-checked': ['◐', 'st-live'], decomposed: ['◐', 'st-live'],
  scaffolded: ['◐', 'st-live'], written: ['●', 'st-live'], done: ['✓', 'st-done'],
  cap: ['!', 'st-trial'], replan: ['↻', 'st-trial'], 'scaffold-failed': ['✗', 'st-stale'],
  'critic-failed': ['✗', 'st-stale'], 'check-failed': ['✗', 'st-stale'],
};
const editNode = (sel) => (sel.kind === 'plan' ? S.plan.nodes[sel.id] : null);   // the goal's status is the anchor's data-status
function openStatusMenu(sel, anchor) {
  const n = editNode(sel);
  const current = anchor.dataset.statusEdit ? anchor.dataset.status : n && n.status;
  if (!n && !anchor.dataset.statusEdit) return;
  const items = sel.kind === 'plan' ? PLAN_STATUSES.map((v) => ({ value: v, mark: STATUS_MARK[v], cls: 'st-' + v }))
    : Object.entries(GOAL_STATUS).map(([v, [mark, cls]]) => ({ value: v, mark, cls }));
  const title = (S.plan.nodes[sel.id] || {}).title || sel.id;
  statusMenu(anchor, { label: sel.kind === 'plan' ? `Status of ${title}` : `Writing-loop status of ${title}`, items, current,
                       pick: (status) => htmx.ajax('POST', ui('status'), { source: '#sel-pick', swap: 'none',
                         values: { kind: sel.kind, node: sel.id, status } }).catch(() => {}) });
}

// The items to decide: going to a place, the diff base (hitlpane.js); their list and detail are the server's.
const hitl = hitlPane({ S, api, openFile, goRange, say, showPage: (page, go) => showPage(page, 0, go) });

// ---- selection --------------------------------------------------------------
// Selecting never changes the layout: a hidden pane stays hidden, a shown one shows the selection.
// opts.stay (an editor comment mark, whose click itself goes to the PDF place): select only;
// opts.quiet (a PDF pin): the PDF scrolls only when the place is off screen.
async function select(sel, opts = {}) {
  if (sel.kind === 'hitl') await hitl.load(sel.id);   // its places: the diff base and the lines to go to
  S.selected = sel;
  S.pinIdle = false;   // a click elsewhere on the PDF greys the selected comment's pin again
  keepPlace();
  // a thread opened: its own view (a draft's box made from a selection is shown as the draft once opened)
  const d = $('detail');
  if (sel.kind === 'thread' && !d.querySelector(`:scope > .thread-detail[data-thread="${sel.id}"], textarea[data-draft="${sel.id}"]`)) {
    loadDetail('thread:' + sel.id, `thread/${sel.id}`).catch((e) => say(e.message, true));
  }
  render();   // a plan node's or an item's detail fetched (drawDetail), unless the panel shows it already
  // selected from the source or the PDF: its row in the lists is scrolled into view
  scrollSelectedRows(true);
  if (opts.stay) return;
  if (sel.kind === 'thread') await loadThreadMark(sel.id);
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
    const at0 = S.plan.nodes[a.node], file0 = at0 && at0.source && at0.source.file;
    if (S.planCheck && file0 && !(S.planCheck.loaded || []).includes(file0)) {   // its file's places on disk now, once
      (S.planExtra = S.planExtra || new Set()).add(file0);
      await refreshPlanCheck(false);
    }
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
    await hitl.go(await hitl.load(a.item), 0, go);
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
    id: t.id, ...at, resolved: t.status === 'resolved', draft: t.status === 'draft', working: isWorking(t),
    active: !S.pinIdle && S.selected && S.selected.kind === 'thread' && S.selected.id === t.id,
    label: t.status === 'draft' ? `Draft comment: ${t.brief}` : `${t.author}: ${t.brief}`,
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

// Show the selection: the lists' rows, the detail panel and the PDF pins.
function render() { drawList(); syncSelection(); drawDetail(); updatePins(); if (diffDesk) diffDesk.update(); /* diff gutter */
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

// ---- the panes: rendered on the server (render.py, panes.py), swapped in by htmx ---------
// The comments list, the plan tree, the items to decide and the detail panel (a thread, a
// plan node with its Goal tab and angles, an item with its verdicts) are the server's HTML:
// each action is a form or button posted by htmx, whose answer puts what it changed in place.
// The page's code only shows or hides them, tells the server what is selected (#sel-thread,
// #sel-pick), fetches the threads' marks data (ui/marks, without their
// messages) for the marks and pins, and keeps what htmx does not: Ctrl+Enter, the
// confirmations' Esc and Cancel, a chip's Details, the text typed in the detail panel's
// boxes across a swap, the reply boxes' unsent text across threads.
const ui = (path) => `/api/p/${S.project}/ui/${path}`;
const urlSel = (() => {   // what the page was loaded with (loadProject): ?thread=, ?node= or ?item=
  const q = new URLSearchParams(location.search);
  return q.get('thread') ? { kind: 'thread', id: q.get('thread') } : q.get('node') ? { kind: 'plan', id: q.get('node') }
    : q.get('item') ? { kind: 'hitl', id: q.get('item') } : null;
})();
let urlPick = urlSel;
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
// 'plan:ID', 'hitl:ID', 'source:...' (a new comment's composer), or null (nothing)
function detailKey() {
  const d = $('detail');
  const t = d.querySelector(':scope > .thread-detail');
  if (t) return 'thread:' + t.dataset.thread;
  const stamp = $('detail-stamp');
  if (stamp && d.contains(stamp)) return stamp.dataset.src.replace('/', ':');
  const draft = d.querySelector('#composer-draft input[name=draft]');
  if (draft && draft.value) return 'thread:' + draft.value;
  return d.querySelector('form.new-comment') ? d.dataset.compose || 'source:?' : null;
}
// a plan node's or an item's detail fetched again (a 304 when it did not change); not while a
// confirmation or an input method holds it (busyTyping), nor while a post is out (its answer brings
// what it changed): then once that ends (catchUp). Its answer is dropped when a post went out after
// it (detailGen): that post's answer is newer.
let detailGen = 0, posting = 0, postAt = 0;
function refreshDetail() {
  if (posting && Date.now() - postAt > 30000) posting = 0;   // (an answer whose end was never seen)
  const stamp = $('detail-stamp');
  if (!stamp || !$('detail').contains(stamp)) return Promise.resolve();
  if (busyTyping() || posting) { detailBehind = true; return Promise.resolve(); }
  detailBehind = false;
  return htmx.ajax('GET', ui(stamp.dataset.src), { source: '#detail-stamp', target: '#detail', swap: 'innerHTML',
    headers: { 'X-Desk-Gen': String(detailGen) } }).catch(() => {});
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
// the selection as the server should know it (sent with every htmx request), its row marked,
// and in the URL (?thread=, ?node=, ?item=), so a reload renders it in the page
function syncSelection() {
  const sel = S.selected || {};
  const id = sel.kind === 'thread' ? sel.id : '';
  $('sel-thread').value = id;
  $('sel-pick').value = sel.kind === 'plan' || sel.kind === 'hitl' ? `${sel.kind}:${sel.id}` : '';
  markRows();
  if (!placed) return;   // the URL's selection is still to be made (loadProject)
  const url = new URL(location.href);
  if (S.project) url.searchParams.set('project', S.project);
  for (const [k, kind] of [['thread', 'thread'], ['node', 'plan'], ['item', 'hitl']]) {
    if (sel.kind === kind) url.searchParams.set(k, sel.id); else url.searchParams.delete(k);
  }
  if (url.href !== location.href) history.replaceState(history.state, '', url);
}
// the server's lists fetched again (htmx; a 304 when one did not change); the first time, the
// ones rendered in the page are used as they are
const LISTS = [['comments-list', 'comments'], ['plan-list', 'plan'], ['hitl-list', 'hitl']];
function reloadLists(which = LISTS.map((l) => l[0])) {
  if (!S.project) return Promise.resolve();
  return Promise.all(LISTS.filter(([id]) => which.includes(id)).map(([id, path]) => {
    const el = $(id);
    if (id === 'comments-list' && el && !el.dataset.etag) {   // not loaded: fetched when its tab shows (drawList)
      if (S.sideTab !== 'comments') return null;
      S.fresh.delete(id);
      return htmx.ajax('GET', ui(path), { source: '#' + id, target: '#' + id, swap: 'outerHTML' });
    }
    const fresh = S.fresh.delete(id);
    if (fresh && el && el.dataset.project === S.project) return null;
    return htmx.ajax('GET', ui(path), { source: '#' + id, target: '#' + id, swap: 'outerHTML' });
  })).then(() => drawList());
}
const reloadComments = () => reloadLists(['comments-list']);
// The threads' marks data (ui/marks: no messages) come by ajax: the open file's for the editor
// marks, the rendered pages' for the PDF pins, one thread's when it is opened from a row;
// S.threads is the union of what was fetched. The comments list swapped with new rows
// (its ETag changed): the fetched parts are asked again, and desk:threads says so.
const markSrc = { file: new Map(), page: new Map(), id: new Map() };
const markAsked = new Set();
let markPages = new Set(), markTimer = 0, markGen = 0;
function unionMarks() {
  const all = new Map();
  for (const src of Object.values(markSrc)) for (const list of src.values()) for (const t of list) all.set(t.id, t);
  return [...all.values()];
}
// fetch parts [[kind, key]...] in ONE request: kind 'file' (key: the path), 'pages' (key: "1,2") or 'id';
// the threads come as one union and are sorted back to the parts. True when they changed S.threads
async function fetchMarks(kind, key) { return fetchParts([[kind, key]]); }
async function fetchParts(parts, poll) {
  const gen = markGen;
  parts = parts.filter(([kind, key]) => !markAsked.has(kind + key));
  if (!parts.length || !S.project) return false;
  for (const [kind, key] of parts) markAsked.add(kind + key);
  const q = parts.map(([kind, key]) => `${kind}=${encodeURIComponent(key)}`).join('&');
  let out = null;
  try { out = await api(ui(`marks?${q}&resolved=1${poll ? '&poll=1' : ''}`)); } catch (e) { /* asked again at the next draw */ }
  for (const [kind, key] of parts) markAsked.delete(kind + key);
  if (!out || gen !== markGen) return false;
  for (const [kind, key] of parts) {
    if (kind === 'pages') {
      const pages = key.split(',');
      for (const n of pages) markSrc.page.set(n, []);
      for (const t of out.threads) {
        const a = t.anchor.type === 'pdf' ? t.anchor.page : t.mark ? t.mark.page : null;
        if (a != null && !pages.includes(String(a))) continue;
        markSrc.page.get(a != null ? String(a) : pages[0]).push(t);   // (a line-placed one: kept with the batch's first page)
      }
    } else if (kind === 'file') markSrc.file.set(key, out.threads.filter((t) => t.anchor.type === 'source' && t.anchor.file === key));
    else markSrc.id.set(key, out.threads.filter((t) => t.id === key));
  }
  const was = S.threads;
  S.threads = unionMarks();
  return JSON.stringify(was) !== JSON.stringify(S.threads);
}
const marksChanged = (was, first) => document.dispatchEvent(new CustomEvent('desk:threads', { detail: { was, first } }));
// the open file's marks (editor) and the thread `id`'s when selected from a row
async function loadFileMarks(path) {
  if (!path || markSrc.file.has(path)) return;
  const was = S.threads;
  if (await fetchMarks('file', path)) marksChanged(was, true);
}
async function loadThreadMark(id) {
  if (!id || S.threads.some((t) => t.id === id)) return;
  const was = S.threads;
  if (await fetchMarks('id', id)) marksChanged(was, true);
}
// a page rendered: its pins, batched with the pages rendered in the next 60 ms
function wantPinPages(n) {
  if (markSrc.page.has(String(n)) || markAsked.has('pages' + n)) return;
  markPages.add(n);
  clearTimeout(markTimer);
  markTimer = setTimeout(async () => {
    const pages = [...markPages].sort((a, b) => a - b).filter((x) => !markSrc.page.has(String(x)));
    markPages = new Set();
    if (!pages.length) return;
    const was = S.threads;
    if (await fetchMarks('pages', pages.join(','))) marksChanged(was, true);
  }, 60);
}
// the comments list was swapped with other rows: the marks fetched so far are fetched again
async function refreshMarks(onlyIfChanged, poll) {
  markGen++;
  markAsked.clear();
  const files = [...markSrc.file.keys()], pages = [...markSrc.page.keys()].map(Number).sort((a, b) => a - b), ids = new Set(markSrc.id.keys());
  if (S.selected && S.selected.kind === 'thread') ids.add(S.selected.id);   // (its status decides what its detail shows)
  const was = S.threads;
  const parts = [...files.map((f) => ['file', f]), ...(pages.length ? [['pages', pages.join(',')]] : []), ...[...ids].map((i) => ['id', i])];
  await fetchParts(parts, poll);   // (ONE request; the browser's ETag makes it a 304 when nothing changed)
  S.threads = unionMarks();
  if (onlyIfChanged && JSON.stringify(was) === JSON.stringify(S.threads)) return;
  marksChanged(was, false);   // (a plan node's or an item's comments are no marks: their lists and detail follow the list too)
}
// desk:threads: the marks, pins and counts; the plan tree and the items to decide (their comment
// chips and verdicts) and the detail panel fetched again when what it shows may have changed
function onThreads(was, first) {
  drawList(); syncSelection(); drawCommentMarks(); updatePins();
  if (groundingMarks) groundingMarks.refreshPop();
  if (statusMarks) statusMarks.update();
  if (first) return;
  refreshPane('plan-list'); refreshPane('hitl-list');
  const sel = S.selected;
  if (sel && (sel.kind === 'plan' || sel.kind === 'hitl')) {
    // (only when the threads on this node / item changed: a poll that found nothing new fetches nothing)
    const on = (t) => (sel.kind === 'plan' ? t.anchor.node : t.anchor.item) === sel.id;
    if (JSON.stringify((was || []).filter(on)) !== JSON.stringify(S.threads.filter(on))) refreshDetail();
  }
  else if (sel && sel.kind === 'thread' && detailKey() === 'thread:' + sel.id) {
    const now = S.threads.find((t) => t.id === sel.id), before = (was || []).find((t) => t.id === sel.id);
    const root = $('detail').querySelector(':scope > .thread-detail'), shown = root ? root.dataset.status : 'draft';
    if (!now || now.status !== shown) loadDetail('thread:' + sel.id + ':' + (now ? now.status : 'gone'), `thread/${sel.id}`);
    else if (root && JSON.stringify(now) !== JSON.stringify(before)) htmx.trigger('#thread-view', 'desk-refresh');
  }
}

// ---- detail panel -----------------------------------------------------------
// A delete or Stop waiting for its confirmation, or an input method composing in a text box
// of the detail panel: a refresh now would disturb it. A box merely in use does not hold the
// refresh back: the swap keeps what was typed in each box, its focus, caret and scroll (keepTyped).
let composing = false;   // compositionstart .. compositionend in the detail panel (wire)
function busyTyping() {
  return composing || !!$('detail').querySelector('details.confirm[open]');
}
let detailBehind = false;   // a refresh of the detail panel skipped (busyTyping): done when that ends
// what held a refresh back ended (a confirmation answered or cancelled, a composition ended, the
// focus gone): the refresh skipped meanwhile happens now, not at the next poll
function catchUp() { setTimeout(() => { if (detailBehind && !busyTyping()) refreshDetail(); }, 0); }

// Show the selection in the detail panel: the server's detail of a thread, a plan node or an item,
// or a new comment's composer; nothing selected: the placeholder.
function drawDetail() {
  const sel = S.selected;
  const load = (key, path) => {   // (shown already: fetched again, a 304 when it did not change)
    if (detailKey() !== key) loadDetail(key, path).catch((e) => say(e.message, true));
    else if (sel.kind !== 'thread' && !placing) refreshDetail();
  };
  if (!sel) {
    delete $('detail').dataset.compose;
    if (detailKey()) $('detail').innerHTML = '<p class="muted">Select a plan node, an item to decide, or a comment.</p>';
  } else if (sel.kind === 'thread') load('thread:' + sel.id, `thread/${sel.id}`);
  else if (sel.kind === 'source') loadCompose(sel).catch((e) => say(e.message, true));
  else if (sel.kind === 'plan' || sel.kind === 'hitl') load(`${sel.kind}:${sel.id}`, `${sel.kind}/${encodeURIComponent(sel.id)}`);
}

// What was typed in the detail panel's boxes (data-keep: a reply, a comment box, the goal, an angle
// being edited, revise feedback) outlives a swap of the panel: a box the swap brings empty, or with
// a draft's text (which may be behind what was typed), gets it back, and the box in use keeps its
// focus, caret and scroll; the boxes of the form just posted do not (they were sent). An open revise
// box stays open.
const typed = { boxes: null, focus: null, sent: new Set(), revise: null };
function keepTyped(root) {
  if (!root || root.id !== 'detail') return;
  const boxes = new Map();
  for (const el of root.querySelectorAll('[data-keep]')) if (el.value && !typed.sent.has(el.dataset.keep)) boxes.set(el.dataset.keep, el.value);
  const a = document.activeElement;
  typed.focus = a && root.contains(a) && a.dataset && a.dataset.keep
    ? [a.dataset.keep, a.selectionStart, a.selectionEnd, a.selectionDirection, a.scrollTop] : null;
  const revise = root.querySelector('.revise-form');
  typed.revise = revise && !typed.sent.has((revise.querySelector('[data-keep]') || {}).dataset?.keep) ? true : null;
  typed.boxes = boxes;
  typed.scroll = root.scrollTop;
  typed.src = detailKey();
}
function putTyped(root) {
  if (!root || root.id !== 'detail' || !typed.boxes) return;
  if (typed.revise) openRevise(root.querySelector('.verdict-box button.revise'), false);
  for (const el of root.querySelectorAll('[data-keep]')) {
    const k = el.dataset.keep;
    if (typed.boxes.has(k) && (!el.value || el.dataset.draft || (typed.focus && typed.focus[0] === k))) el.value = typed.boxes.get(k);
    if (typed.focus && typed.focus[0] === k) {
      el.focus({ preventScroll: true });
      if (typed.focus[2] <= el.value.length) { el.setSelectionRange(typed.focus[1], typed.focus[2], typed.focus[3] || 'none'); el.scrollTop = typed.focus[4]; }
    }
  }
  if (typed.src && detailKey() === typed.src) root.scrollTop = typed.scroll;
  typed.boxes = null; typed.focus = null;
}
// an item's Revise: its feedback box (from the item's template), focused; Esc or Cancel closes it
function openRevise(button, focus = true) {
  const box = button && button.closest('.verdict-box');
  if (!box || box.querySelector('.revise-form')) return;
  const slot = box.querySelector('.revise-slot');
  slot.append(box.querySelector('template.revise-template').content.cloneNode(true));
  htmx.process(slot);
  button.setAttribute('aria-expanded', 'true');
  if (focus) slot.querySelector('textarea').focus();
}
function closeRevise(form) {
  const box = form.closest('.verdict-box');
  form.remove();
  const b = box && box.querySelector('button.revise');
  if (b) { b.setAttribute('aria-expanded', 'false'); b.focus(); }
}

// a source anchor as sent: its place was taken from the editor's copy of the file; edited since? (sha, dirty)
// (from the PDF's words: the range of the text the build compiled, `base`; the server checks it)
function sentAnchor(anchor) {
  const doc = anchor.type === 'source' && S.docs.get(anchor.file);
  return anchor.type === 'source' && !anchor.base ? { ...anchor, dirty: anchor.dirty || !doc || doc.dirty || doc.sha !== anchor.sha } : anchor;
}

// A review action posted as JSON (grounding's redo), then the comments fetched again.
async function act(path, body) {
  try {
    const out = await api(`/api/p/${S.project}/${path}`, body);
    await refreshReview(true);
    return out;
  } catch (e) { say(e.message, true); return null; }
}

// The unsent text of a thread's reply box, by thread id: shown again when the thread is
// opened again, kept per project by the server across a reload; gone once the reply is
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

// how long ago an ISO time was: "12 s ago", "3 min ago", "1 h 5 min ago"
function ago(iso) {
  const s = Math.max(0, Math.round((Date.now() - new Date(iso)) / 1000));
  if (isNaN(s)) return '';
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return `${Math.floor(s / 3600)} h ${Math.floor(s / 60) % 60} min ago`;
}

// ---- data -------------------------------------------------------------------
// The build's status, a plan node's or an item's detail (its angles, a 304 when unchanged) and
// (comments, unless false: htmx polls the list itself) the comments list; a change of the
// threads is shown by onThreads (desk:threads).
// (status: false on the periodic round: /live's stamps tell when the repo or the build changed)
async function refreshReview(force, comments = true, detail = true, withStatus = true) {
  if (!S.project) return;
  const fresh = S.repoFresh; S.repoFresh = false;   // the manifest just fetched carries the repo state
  const [status] = await Promise.all([withStatus ? (fresh ? { bundle: S.manifest.bundle_id, repo: S.repo } : api(`/api/p/${S.project}/status`)) : null, comments ? reloadComments() : null, detail ? refreshDetail() : null]);
  if (!status) return;
  S.repo = status.repo;
  if (!B.info) pollBuild();         // the build state: its own request, then /live's build stamp
  const watched = B.watch;          // a build this page saw running reloads the page itself (buildDone)
  const compile = B.info, fromBuild = compile && compile.build && compile.build.bundle === status.bundle;
  if (status.bundle !== S.manifest.bundle_id && !(fromBuild && watched)) newBundle(status.bundle);
  updateStale();
  if (statusMarks) statusMarks.update();   // status marks: a new plan after a republish
}

async function loadProject(id) {
  storePlace();                     // the place in the project being left
  S.project = id; placed = false;
  // the server renders this project's comments in the page next time (server.py index)
  document.cookie = `rd_project=${encodeURIComponent(id)}; path=/; max-age=31536000; SameSite=Strict`;
  S.docs.clear(); S.selected = null; S.planCheck = null; S.planExtra = null; S.planStamp = undefined; S.planFiles = undefined; S.planSync = undefined; S.repoStamp = S.buildStamp = undefined;
  if (!(BOOT && BOOT.project === id && BOOT.file)) clearEditor();   // (the page's own file stays in the editor)
  const loading = say('Loading…');   // cleared at the end unless the reviewer was told something meanwhile (a save)
  await Promise.all([fetchBundle(id), loadSettings(id), reloadLists(['plan-list', 'hitl-list'])]);
  await refreshReview(true, true, false);   // (the detail: shown by putPlace)
  const state = await useProject(id, (p) => api(`/api/p/${encodeURIComponent(p)}/ui/state`));
  let saved = state.place || state.sideTab ? placeFromServer(state.place, state.sideTab) : null;
  // what the URL names (?thread=, ?node=, ?item=: rendered in the page by the server) is the one selected
  const named = urlPick;
  urlPick = null;   // the page's first project only
  if (named) saved = { ...(saved || {}), sel: named };
  await putPlace(saved || {});
  unsay(loading);
}

async function loadPdf(place) {
  pdf.highlight([]);
  const pages = await pdf.load(`/api/p/${S.project}/pdf?b=${encodeURIComponent(S.manifest.bundle_id)}`, place);
  pdf.restore(place && place.page > pages ? { ...place, page: pages } : place);   // a shorter PDF: its last page
  $('page-count').textContent = pages;
  $('page').max = pages;
  updatePins();
}

// The \label places the page needs come per plan node key and per open file (GET labels?keys=&file=),
// not all with the page; a new index replaces S.labels so the status marks redraw.
function planLabelKeys(plan) {
  const keys = new Set();
  for (const n of Object.values((plan && plan.nodes) || {})) {
    const s = n.source;
    if (s && s.how === 'label' && s.label) keys.add(s.label);
  }
  return [...keys].sort();
}
const labelsAsked = new Set();
async function loadLabels({ keys, file }) {
  const id = S.project, bundle = S.manifest && S.manifest.bundle_id;
  const q = new URLSearchParams(); if (keys) q.set('keys', keys); if (file) q.set('file', file);
  const asked = `${bundle}?${q}`;
  if ((!keys && !file) || labelsAsked.has(asked)) return;
  labelsAsked.add(asked);
  try {
    const data = await api(`/api/p/${id}/labels?${q}`);
    if (S.project !== id || !S.manifest || S.manifest.bundle_id !== bundle) return;
    S.labels = S.labels.with(data);
    if (statusMarks) statusMarks.update();
  } catch (e) { labelsAsked.delete(asked); }   // a server without labels: no label has a place
}

// The bundle's manifest, plan, hitl and SyncTeX index.
async function fetchBundle(id) {
  const [info, plan] = await Promise.all([
    embedded(id, 'manifest', `/api/p/${id}/manifest`), embedded(id, 'plan', `/api/p/${id}/plan`)]);
  S.manifest = info.manifest; S.repo = info.repo; S.repoFresh = true; S.plan = plan; S.hitl = { sections: [], items: [] };   // (items: those fetched, hitlpane.js)
  S.sync = new SyncIndex(`/api/p/${id}/synctex/lines`, api, () => {   // the forward lookups (sync.js) come after the first paint
    if (S.project !== id) return;
    drawFiles(); updatePins(); if (statusMarks) statusMarks.update();
  });
  S.sync.loadNames();
  S.labels = new LabelIndex(null);
  loadLabels({ keys: planLabelKeys(plan).join(',') });   // the places of the plan nodes' labels only
  S.files = new Set(S.manifest.source.files);
  if (groundingMarks) groundingMarks.load(id, embedded(id, 'grounding', `/api/p/${id}/grounding`)).catch((e) => say(e.message, true));   // grounding
  refreshPlanCheck(false);          // plan markers (the plan tree: the page's own, or fetched again by reloadBundle)
  drawFiles();
  const src = S.manifest.source;
  if ($('bundle-info').classList.contains('warn-text')) $('bundle-info').classList.remove('warn-text');
  // the build facts are in the settings panel (gear); the header keeps only the compile level
  const b = S.manifest.build;
  const level = b && b.level && b.level !== 'normal' ? b.level : null;   // compile level (bundle.LEVELS)
  const facts = [
    `PDF built ${when(S.manifest.created)}` +
      (src.commit ? ` from ${src.commit.slice(0, 8)}${src.dirty ? '+' : ''}` : ''),
    S.manifest.pdf.pages ? `${S.manifest.pdf.pages} pages` +
      (b ? `, compiled${b.engine ? ' with ' + (ENGINE_NAMES[b.engine] || b.engine) : ''} in ${b.seconds} s` : '') +
      (b && b.passes ? ` (${b.passes} LaTeX pass${b.passes > 1 ? 'es' : ''})` : '') : null,
    S.manifest.synctex.available ? null : 'No SyncTeX data: links use page numbers',
    level ? `Compiled ${levelText(b)}; compile Full for the final PDF` : null].filter(Boolean);
  const factsEl = $('bundle-facts'), key = JSON.stringify(facts);
  if (factsEl.dataset.facts !== key) {
    factsEl.dataset.facts = key;
    factsEl.replaceChildren(...facts.map((t) => h('span', { class: 'tip-line' }, t)));
  }
  setText($('bundle-info'), level ? levelText(b, true) : '');
  document.title = `${S.manifest.title} · Review desk`;
}

// ---- the reader's place ------------------------------------------------------------
// Open file, cursor and scroll, selection, tabs, list scroll and PDF place: kept
// across a Compile reload (reloadBundle) and, per project by the server, across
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
    const sel = p.sel;
    if (sel && sel.kind === 'hitl') await hitl.load(sel.id);   // (its places, for the diff base)
    if (sel && sel.kind === 'thread') await loadThreadMark(sel.id);
    const ok = sel && { plan: () => !!S.plan.nodes[sel.id], hitl: () => S.hitl.items.some((i) => i.id === sel.id),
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

function storePlace(now) {
  clearTimeout(placeTimer); placeTimer = 0;
  if (!S.project || !placed || placing || B.reloading) return;
  const p = takePlace();
  viewSet({ place: placeToServer(p), sideTab: p.sideTab || null }, now ? { now: true } : undefined);
}

function keepPlace() { if (!placeTimer) placeTimer = setTimeout(storePlace, 400); }

// A new bundle of the same project (after Compile): reload everything in place.
async function reloadBundle() {
  if (B.reloading) return;
  B.reloading = true;
  try {
    const keep = takePlace();
    await fetchBundle(S.project);
    S.docs.clear();   // (S.current stays: openFile keeps the shown doc when the file is unchanged)
    refreshPane('plan-list'); refreshPane('hitl-list');   // (the bundle's items to decide, its plan places)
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
// the plan sync icon beside the build's info icon (panes.py plan_sync; the /live field plan_sync; none
// without a plan_sync config): fetched again from the server when the sync's state changes
function refreshPlanSync(st) {
  const key = JSON.stringify(st || null);
  if (S.planSync === undefined && $('plan-sync').dataset.project === S.project) { S.planSync = key; return; }   // rendered with the page
  if (key === S.planSync) return;
  S.planSync = key;
  htmx.ajax('GET', ui('plansync'), { source: '#plan-sync', target: '#plan-sync', swap: 'outerHTML' }).catch(() => {});
}

async function pollLive() {
  if (!S.project || !S.manifest || B.reloading) return;
  const open = [...S.docs.keys()].map(encodeURIComponent).join(',');
  const live = await api(`/api/p/${S.project}/live${open ? `?open=${open}` : ''}`);
  refreshPlanSync(live.plan_sync);
  // the desk was updated since this page loaded: its new code (icons, fixes) only comes with a page reload
  if (S.page === undefined) S.page = live.page;
  else if (live.page !== S.page) {
    $('bundle-info').textContent = 'The desk was updated. Reload the page to use the new version.';
    $('bundle-info').classList.add('warn-text');
  }
  // the repo (a source file changed on disk) or the build (one started, finished) changed: the details come
  const repoStamp = JSON.stringify([live.bundle, live.files_digest]), buildStamp = JSON.stringify(live.build);
  if (S.repoStamp !== undefined && repoStamp !== S.repoStamp) refreshReview(false, false, false).catch(() => {});
  if (S.buildStamp !== undefined && buildStamp !== S.buildStamp && !B.poll) pollBuild();
  S.repoStamp = repoStamp; S.buildStamp = buildStamp;
  if (live.bundle !== S.manifest.bundle_id) newBundle(live.bundle);
  else if (groundingMarks && live.grounding !== groundingMarks.stamp) await groundingMarks.load(S.project);
  // HEAD moved (a commit made outside the desk): the change bars are against the new HEAD
  if (live.head !== undefined && S.head !== undefined && live.head !== S.head && diffDesk) diffDesk.reset();
  S.head = live.head;
  // a plan file or goal data changed on disk (a node added, a status set outside the desk): the plan read
  // again (the server's plan is the one on disk now), so its nodes and their marks show without a build
  if (S.planFiles !== undefined && live.plan !== S.planFiles && live.bundle === S.manifest.bundle_id) refreshPlan();
  S.planFiles = live.plan;
  // plan markers: a source file or a plan file changed on disk (open in the editor or not): check again (the
  // editor marks and the plan tree)
  const planStamp = JSON.stringify([live.plan, live.files_digest]);
  if (S.planStamp !== undefined && planStamp !== S.planStamp) {
    refreshPlanCheck();
    if (S.selected && S.selected.kind === 'plan') refreshDetail();   // its place
  }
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
  const v = viewGet('compileLevel');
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
  setHidden(btn, !info.can_build);
  const run = runningBuild(), b = info.build;
  setHidden($('compile-level-label'), !info.can_build);
  if ($('compile-level').value !== compileLevel()) $('compile-level').value = compileLevel();
  setText(btn, run ? 'Compiling…' : 'Compile');
  setAttr(btn, 'aria-busy', run ? 'true' : 'false');
  const cls = ['link', 'small'];
  let text = '';
  if (run && run.project !== S.project) {
    text = `Another build is running (${run.project}, started by ${run.user}, ${secondsSince(run)} s)`;
    cls.push('running');
  } else if (run && run.full_build) {   // a part build that runs as a full one (the reason on hover)
    text = `Full compile instead · ${secondsSince(run)} s · started by ${run.user}`;
    cls.push('running');
  } else if (run) {
    text = `Compiling${levelText(run) ? ' · ' + levelText(run) : ''} · ${secondsSince(run)} s · started by ${run.user}`;
    cls.push('running');
  } else if (b && b.state === 'ok') {
    const n = (b.latex_errors || []).length;
    text = (b.full_build ? 'Compiled (full)' : `Compiled${levelText(b) ? ' · ' + levelText(b) : ''}`) +
      ` in ${b.seconds} s by ${b.user}` + (n ? ` · ${n} LaTeX error${n > 1 ? 's' : ''}` : '') +
      // the build with the desk's marks failed, so this PDF was built without them (bundle.run_build)
      (b.marks_dropped ? ` · built without marks: the build with marks failed (${b.marks_dropped})` : '');
    if (n || b.marks_dropped) cls.push('failed');
  } else if (b && b.state === 'failed') {
    text = `Compile failed (started by ${b.user}) · show log`;
    cls.push('failed');
  } else if (b && b.state === 'interrupted') {
    text = 'Last build was interrupted';
  }
  const full = run ? run.project === S.project && run.full_build : b && b.state === 'ok' && b.full_build;
  const icon = full ? h('span', { class: 'full-icon', 'aria-hidden': 'true' }) : null;
  if (icon) icon.innerHTML = HOURGLASS;
  // a clean finished build: only an info icon, its text on hover (a click opens the log as before)
  const clean = !run && b && b.state === 'ok' && !(b.latex_errors || []).length && !b.marks_dropped;
  if (clean) {   // no text: the icon style of #stale, not a link; the hourglass beside it at the same height
    cls.splice(0, cls.length, 'status-icon', 'info');
    if (icon) icon.classList.add('status-icon');
  }
  const partInstead = !full && (run ? run.project === S.project && run.part_build : b && b.state === 'ok' && b.part_build);
  const title = full ? `${clean ? text + '\n' : ''}Full compile instead of the ${insteadOf(run || b)}: ${full}. Click for the build log`
    : partInstead ? `${clean ? text + '\n' : ''}Edited part only instead of the part alone: ${partInstead}. Click for the build log`
    : clean ? `${text}\nClick for the build log` : levelText(run || b || {}) ? `${text}\nShow the build log` : 'Show the build log';
  // written only when something shown changed: the same build drawn again leaves the DOM alone
  const key = JSON.stringify([cls, text, !!icon, clean, title, !text]);
  if (st.dataset.key !== key) {
    st.dataset.key = key;
    setAttr(st, 'class', cls.join(' '));
    const same = !icon && !clean && st.childNodes.length === (text ? 1 : 0) && st.textContent === text;   // the text already shown
    if (!same) {
      st.replaceChildren(...(icon ? [icon] : []), ...(clean ? [] : [text]));
      if (clean) st.insertAdjacentHTML('beforeend', INFO);
    }
    setAttr(st, 'aria-label', text);
    setAttr(st, 'title', title);
    setHidden(st, !text);
  }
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

// the page's start has the engine only (the compile levels); the model and its list come once, when the
// gear opens or the ask button first shows (ensureSettings)
async function loadSettings(id) {
  const out = await embedded(id, 'settings', `/api/p/${id}/settings`);
  S.engine = out.engine; S.engines = out.engines || [];   // the project's LaTeX engine; null: no build
  if (out.models) { S.defaultModel = out.default_model; S.models = out.models; S.settingsLoaded = id; }
  else S.settingsLoaded = null;
  drawSettings();
}
async function ensureSettings() {
  if (S.settingsLoaded === S.project) return;
  const id = S.project; S.settingsLoaded = id;
  try {
    const out = await api(`/api/p/${id}/settings`);
    if (S.project !== id) return;
    S.defaultModel = out.default_model; S.models = out.models; S.engine = out.engine; S.engines = out.engines || [];
    drawSettings();
    if (window.reviewDesk.selComment) window.reviewDesk.selComment.place();
  } catch (e) { S.settingsLoaded = null; }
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
  for (const o of $('compile-level').options) setHidden(o, o.value !== 'normal' && S.engine !== 'lualatex');
  if ($('compile-level').value !== compileLevel()) $('compile-level').value = compileLevel();
  setText($('user-name'), S.user ? S.user.name : '');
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
    ensureSettings();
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
// The panes' htmx requests and answers (see "the panes" above).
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
  document.addEventListener('desk:threads', (ev) => onThreads(ev.detail.was, ev.detail.first));
  document.addEventListener('htmx:configRequest', (ev) => {
    const elt = ev.detail.elt, p = ev.detail.parameters;
    // a fragment polled again: the server answers 304, and nothing is swapped, when it did not change
    if (ev.detail.verb === 'get' && elt.dataset && elt.dataset.etag) ev.detail.headers['If-None-Match'] = `"${elt.dataset.etag}"`;
    // a source anchor as sent: edited in the editor since it was taken? (sentAnchor; the server refuses one that was)
    if (p.anchor) { try { p.anchor = JSON.stringify(sentAnchor(JSON.parse(p.anchor))); } catch (e) { /* not JSON: the server says so */ } }
  });
  // the polls wait while the page is hidden; it refreshes when shown again (visibilitychange)
  document.addEventListener('htmx:beforeRequest', (ev) => {
    const elt = ev.detail.elt;
    if ((document.hidden || !S.user) && elt.dataset && elt.dataset.poll) { ev.preventDefault(); return; }
    // Add node, Create node: not on a file with unsaved edits (the server writes the file on disk)
    const doc = elt.dataset && elt.dataset.file && elt.matches('.add-node, .create-node') && S.docs.get(elt.dataset.file);
    if (doc && doc.dirty) {
      ev.preventDefault();
      say(`${elt.dataset.file} has unsaved edits: save them first, then ${elt.matches('.add-node') ? 'add' : 'create'} the node`, true);
      return;
    }
    // a form sent (or a button of one): its boxes' text is not kept across the swap of its answer (keepTyped)
    const form = elt.tagName === 'FORM' ? elt : elt.tagName === 'BUTTON' ? elt.closest('form') : null;
    if (form) ev.detail.xhr.deskSent = [...form.querySelectorAll('[data-keep]')].map((box) => box.dataset.keep);
    // a post out (refreshDetail); answered or failed (loadend: after its answer is swapped in, wherever its element went), a
    // refresh held back meanwhile happens now
    if (ev.detail.requestConfig && ev.detail.requestConfig.verb !== 'get') {
      detailGen++; posting++; postAt = Date.now();
      ev.detail.xhr.addEventListener('loadend', () => { posting = Math.max(0, posting - 1); catchUp(); }, { once: true });
    }
  });
  // (its answer is swapped between these two, in one task)
  document.addEventListener('htmx:beforeOnLoad', (ev) => { typed.sent = new Set(ev.detail.xhr.deskSent || []); });
  document.addEventListener('htmx:afterOnLoad', () => { typed.sent = new Set(); });
  document.addEventListener('htmx:responseError', (ev) => {
    const xhr = ev.detail.xhr;
    let data = null;
    try { data = JSON.parse(xhr.responseText); } catch (e) { /* not JSON */ }
    if (xhr.status === 401) { showLogin(); return; }
    if (xhr.status === 409 && data && data.gone) refreshReview(true).catch(() => {});   // deleted elsewhere
    if (ev.detail.elt && ev.detail.elt.matches && ev.detail.elt.matches('.add-node, .create-node, .remove-node')) refreshPlanCheck();
    say((data && data.error) || xhr.statusText || `Request failed (${xhr.status})`, true);
  });
  document.addEventListener('htmx:sendError', () => say('No answer from the server', true));
  // the server's events (HX-Trigger, server.py ui): a thread selected (posted), a draft made, a reply sent, a message,
  // the plan changed here (desk-plan)
  const selected = (id) => { S.selected = id ? { kind: 'thread', id } : null; syncSelection(); updatePins(); keepPlace(); };
  document.addEventListener('desk-plan', (ev) => { onPlanChanged(ev.detail).catch((e) => say(e.message, true)); });
  // a comments poll answered with only the changed rows (out of band): the list's own ETag and count move on
  document.addEventListener('desk-comments-meta', (ev) => {
    const cl = $('comments-list');
    if (!cl) return;
    cl.dataset.etag = ev.detail.etag;
    cl.dataset.count = ev.detail.count;
    commentsTag = ev.detail.etag;
    refreshMarks().catch(() => {});
  });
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
  document.addEventListener('htmx:beforeSwap', (ev) => {
    const gen = ((ev.detail.requestConfig || {}).headers || {})['X-Desk-Gen'];
    if (gen !== undefined && gen !== String(detailGen)) { ev.detail.shouldSwap = false; return; }   // a refresh older than a post
    remember(ev); keepTyped(ev.detail.target);
  });
  document.addEventListener('htmx:oobBeforeSwap', (ev) => { remember(ev); keepTyped(ev.detail.target); });
  // (oobAfterSwap comes once for each element swapped in: what follows a swap runs once, before the page is drawn)
  let due = false;
  const afterSwap = (ev) => {
    putTyped(ev.detail.target);
    if (due) return;
    due = true;
    queueMicrotask(() => { due = false; restoreUi(); drawList(); });
  };
  document.addEventListener('htmx:afterSwap', afterSwap);
  document.addEventListener('htmx:oobAfterSwap', afterSwap);
  document.addEventListener('htmx:load', (ev) => {
    const root = ev.detail.elt;
    if (!root.querySelectorAll) return;
    // a reply box shows its unsent text again (kept per thread across a reload: replyStore)
    for (const box of root.querySelectorAll('textarea[data-reply-for]')) if (!box.value) box.value = replyStore()[box.dataset.replyFor] || '';
    if (root.id === 'comments-list' && root.dataset.etag && root.dataset.project === S.project) {
      const same = commentsSeen === S.project && commentsTag === root.dataset.etag, first = commentsSeen !== S.project;
      commentsSeen = S.project; commentsTag = root.dataset.etag;
      if (!first && !same) refreshMarks().catch(() => {});   // (the first arrival, or the same rows again: nothing changed)
    }
  });
  // a confirmation: its question focused when it opens; Esc or Cancel closes it
  document.addEventListener('toggle', (ev) => {
    const d = ev.target;
    if (!d.matches || !d.matches('details.confirm[id]')) return;
    if (d.open) kept.open.add(d.id); else kept.open.delete(d.id);
  }, true);
  // a comment row's Delete: the page's one confirmation, filled from the row's data-id and placed under it
  const rc = $('row-confirm');
  const closeRow = (focus) => { if (rc.hidden) return; const id = rc.dataset.id; rc.hidden = true; rc.dataset.id = '';
    if (focus) { const b = document.querySelector(`#comments-list .thread-row[data-id="${id}"] .row-delete`); if (b) b.focus(); } };
  document.addEventListener('click', (ev) => {
    const t = ev.target;
    const del = t.closest('#comments-list .row-delete[data-del]'), delId = del && del.closest('.thread-row').dataset.id;
    if (del) {
      const same = !rc.hidden && rc.dataset.id === delId;
      closeRow(false);
      if (same) return;
      rc.dataset.id = delId; rc.dataset.del = del.dataset.del;
      rc.firstElementChild.textContent = del.dataset.del === 'draft' ? 'Delete this draft?' : 'Delete this comment and its replies?';
      rc.setAttribute('aria-label', rc.firstElementChild.textContent);
      const r = del.closest('.thread-row').getBoundingClientRect();
      rc.hidden = false;
      rc.style.top = `${r.bottom - 2}px`; rc.style.right = `${Math.max(6, window.innerWidth - r.right + 6)}px`;
      rc.querySelector('button.danger').focus();
      return;
    }
    if (t.closest('#row-confirm button.cancel')) { closeRow(true); return; }
    if (t.closest('#row-confirm button.danger')) {
      const id = rc.dataset.id, draft = rc.dataset.del === 'draft';
      closeRow(false);
      htmx.ajax('POST', ui(`thread/${id}/${draft ? 'discard' : 'delete'}`), { source: '#sel-thread', swap: 'none',
        values: draft ? {} : { all: '1' } }).catch(() => {});
      return;
    }
    if (!rc.hidden && !t.closest('#row-confirm')) closeRow(false);
  }, true);
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !rc.hidden) { ev.preventDefault(); ev.stopPropagation(); closeRow(true); } }, true);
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
      loadThreadMark(go.dataset.go).then(() => {
        const thread = S.threads.find((x) => x.id === go.dataset.go);
        if (thread) return goAnchor(thread);
      }).catch((e) => say(e.message, true));
      return;
    }
    const row = t.closest('#comments-list .thread-row');
    if (row && !t.closest('.row-actions')) { select({ kind: 'thread', id: row.dataset.id }); return; }
    // the plan tree: a status icon opens the status menu, a twist folds, a row selects its node; a paragraph
    // change's row selects its lines (its Add node or Create node button is the server's)
    const status = t.closest('button.status-edit[data-status-edit]');
    if (status) { ev.stopPropagation(); openStatusMenu({ kind: status.dataset.statusKind, id: status.dataset.statusEdit }, status); return; }
    const fold = t.closest('#plan-list .twist[data-fold]');
    if (fold) { toggleFold(fold.dataset.fold); return; }
    if (t.closest('#plan-list button, #hitl-list button')) return;
    const node = t.closest('#plan-list .plan-row');
    if (node) { select({ kind: 'plan', id: node.dataset.id }); return; }
    const para = t.closest('#plan-list .para-row');
    if (para) { goLines(para.dataset.file, +para.dataset.line, +para.dataset.end, { stay: true }).catch((e) => say(e.message, true)); return; }
    const item = t.closest('#hitl-list .hitl-row');
    if (item) { select({ kind: 'hitl', id: item.dataset.id }); return; }
    // the detail panel: a plan node's place, an item's places, an item's Revise and its Cancel
    const goPlan = t.closest('#detail a.go-plan');
    if (goPlan) { ev.preventDefault(); select({ kind: 'plan', id: goPlan.dataset.node }); return; }
    const goPlace = t.closest('#detail a.go-place');
    if (goPlace) {
      ev.preventDefault();
      hitl.load(goPlace.dataset.item).then((item) => hitl.go(item, +goPlace.dataset.index)).catch((e) => say(e.message, true));
      return;
    }
    const revise = t.closest('#detail .verdict-box button.revise');
    if (revise) { openRevise(revise); return; }
    const reviseCancel = t.closest('#detail .revise-form .revise-cancel');
    if (reviseCancel) closeRevise(reviseCancel.closest('form'));
  });
  document.addEventListener('keydown', (ev) => {
    const t = ev.target;
    if (ev.key === 'Escape' && t.closest) {
      const d = t.closest('details.confirm[open]');
      if (d) { ev.preventDefault(); ev.stopPropagation(); closeConfirm(d); }
      const revise = t.closest('#detail .revise-form');
      if (revise) { ev.preventDefault(); ev.stopPropagation(); closeRevise(revise); }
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
      drawList(); storePlace(true);
    });
  }
  // the lists' filters, "open only" and "show settled" are the server's (sent with each htmx request)
  let planFiltering = 0, filtering = 0;
  $('filter').addEventListener('input', () => {
    clearTimeout(planFiltering);
    planFiltering = setTimeout(() => refreshPane('plan-list'), 120);
  });
  $('side-filter').addEventListener('input', () => {
    clearTimeout(filtering);
    filtering = setTimeout(() => { refreshPane('hitl-list'); reloadComments().catch(() => {}); }, 200);
  });
  $('open-only').addEventListener('change', () => { drawCommentMarks(); updatePins(); reloadComments().catch(() => {}); });
  // the Comments toggle: comment marks in the editor and pins in the PDF (a new comment's pin stays)
  S.commentsHidden = !toggleOf('comments', true);
  setAttr($('comments-toggle'), 'aria-pressed', String(!S.commentsHidden));
  $('comments-toggle').addEventListener('click', () => {
    S.commentsHidden = !S.commentsHidden;
    viewToggle('comments', !S.commentsHidden);
    setAttr($('comments-toggle'), 'aria-pressed', String(!S.commentsHidden));
    drawCommentMarks(); updatePins();
  });
  $('show-settled').addEventListener('change', () => refreshPane('hitl-list'));
  $('project').addEventListener('change', () => {
    if (dirtyFiles().length && !confirm('There are unsaved edits. Switch project anyway?')) { $('project').value = S.project; return; }
    viewSet({ project: $('project').value }, { now: true });
    loadProject($('project').value).catch((e) => say(e.message, true));
  });
  $('compile').addEventListener('click', () => {
    if (runningBuild()) { $('build-dialog').showModal(); drawBuildDialog(); } else compile();
  });
  $('build-status').addEventListener('click', () => { $('build-dialog').showModal(); drawBuildDialog(); });
  try {   // compile level, per viewer; the old Fast compile checkbox's key has no level now
    localStorage.removeItem('rd-fast-compile');
  } catch (e) { /* private mode */ }
  if ($('compile-level').value !== compileLevel()) $('compile-level').value = compileLevel();
  $('compile-level').addEventListener('change', () => {
    viewSet({ compileLevel: $('compile-level').value }, { now: true });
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
  window.addEventListener('pagehide', () => { storePlace(); flushView(true); });
  window.addEventListener('beforeunload', (ev) => { if (dirtyFiles().length) { ev.preventDefault(); ev.returnValue = ''; } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && S.project) { refreshReview().catch(() => {}); pollBuild(); } });   // the build state too: only /live's stamp brings it otherwise
  wireComments();
  // what held a refresh back ended (busyTyping): the refresh skipped meanwhile (catchUp)
  $('detail').addEventListener('compositionstart', () => { composing = true; });
  $('detail').addEventListener('compositionend', () => { composing = false; catchUp(); });
  $('detail').addEventListener('toggle', catchUp, true);   // a confirmation closed
  $('detail').addEventListener('focusout', (ev) => {
    if ($('detail').contains(ev.relatedTarget)) return;
    composing = false;
    catchUp();
  });
  // the build's status (and a plan node's or an item's detail, a 304 when unchanged) every 20 s; every 4 s while an
  // @claude request is queued or being worked on (TIMING); the comments list polls itself at the same pace (htmx)
  let lastRefresh = Date.now();
  setInterval(() => {
    if (document.hidden || !S.project || !S.user) return;
    const live = pollLive().catch(() => {});
    const pending = (S.threads || []).some((t) => t.request);
    if (pending) refreshMarks(true, true).catch(() => {});   // (a request's state moves: the comments list may be on another tab, not polling)
    if (!pending && Date.now() - lastRefresh < 5 * TIMING.poll) { live.then(() => { polls++; }); return; }
    lastRefresh = Date.now();
    Promise.all([live, refreshReview(false, false, !pending, false).catch(() => {})]).then(() => { polls++; });   // (a pending request's state moves in the marks: onThreads fetches the detail when its node's threads changed)
  }, TIMING.poll);

  // the age of each step shown (a request chip, render.py) goes on between the polls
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
  setText($('user-name'), S.user.name);
  const projects = await api('/api/projects');
  $('project').replaceChildren(...projects.map((p) => h('option', { value: p.id }, p.title)));
  if (!projects.length) { say('No project is published yet. Run: review-desk publish PROJECT', true); return; }
  let wanted = new URLSearchParams(location.search).get('project');
  wanted = wanted || viewGet('project');
  const id = projects.some((p) => p.id === wanted) ? wanted : projects[0].id;
  $('project').value = id;
  viewSet({ project: id }, { now: true });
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
  S.fresh = new Set(LISTS.map((l) => l[0]));   // the lists rendered in the page: used as they are when their project is loaded (reloadLists)
  window.reviewDesk = { ensureSettings, S, pdf, cm, layout, openFile, save, refreshPlanCheck, hitlBase: hitl.baseFor,          // for the browser tests and for debugging
                        timing: TIMING, get polls() { return polls; },
                        get detailState() { return { posting, detailBehind, detailGen, key: detailKey(), sel: S.selected }; } };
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
  pdf.bus.on("pagerendered", (e) => { wantPinPages(e.pageNumber); if (S.sync) S.sync.want(e.pageNumber); });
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
  groundingMarks = new Grounding({ cm, pdf, S, api, curLineOf, openThread, delay: TIMING.hover,
    redo: async (body, what) => {
      const out = await act('grounding/redo', body);
      if (out) { await loadThreadMark(out.thread.id); openThread(out.thread.id); say(out.created ? `Asked Claude: ${what}` : `Already asked Claude: ${what}`); }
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
