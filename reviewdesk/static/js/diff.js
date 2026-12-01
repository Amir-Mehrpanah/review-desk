// Changes against a base revision, like VS Code's diff gutter.
// - Editor: a narrow CodeMirror gutter left of the line numbers marks the lines of the
//   open file changed against the base (blue bar modified, green bar added, red
//   triangle where lines were deleted). A click on a mark (or Alt-D on its line)
//   opens a line widget under the hunk with the old lines (red) and the new (green),
//   the changed words of a modified hunk in a stronger colour (like VS Code);
//   a second click, the close button or Esc closes it.
// - PDF: a thin bar in the page margin beside the SyncTeX rects of each hunk, for the
//   open file and the files of the selected hitl item. A click opens a popover with
//   the same old and new lines; a second click, Esc or a click elsewhere closes it.
// The base of a file is the selected hitl item's `base` for the item's own lines when
// the file is one of its places (the whole file when a place has no lines), and HEAD
// (the source repository's HEAD now) for every other line. Hunks come from GET /api/p/P/diff
// (reviewdesk/diff.py) on the saved file: they are fetched again after a save.
// Commit: against HEAD, the change view has [Commit] (this hunk) and [Commit file] (all
// hunks of the file): a message field, then POST /api/p/P/commit (reviewdesk/source.py)
// commits in the source repository; "Committed <hash>", then the marks are refetched.
import { h } from './dom.js';

export const GUTTER = 'rd-diff';
const WHAT = { modified: 'Modified', added: 'Added', deleted: 'Deleted' };
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// "lines 6-7" of a hunk in the new text (a deletion: where the lines were)
export function hunkLines(hunk) {
  if (hunk.kind === 'deleted') return `${plural(hunk.old.length, 'line')} removed before line ${hunk.start}`;
  const last = hunk.start + hunk.count - 1;
  return last > hunk.start ? `lines ${hunk.start}-${last}` : `line ${hunk.start}`;
}

// "path:6-7" for a commit message (a deletion: the line it stood before)
function hunkRef(path, hunk) {
  const last = hunk.start + hunk.count - 1;
  return `${path}:${last > hunk.start ? `${hunk.start}-${last}` : hunk.start}`;
}

// [Commit] [Commit file] under a hunk. actions: {path, commit(hunk | null, message) ->
// promise of {short}, done()}. A button opens a message field (prefilled) with Commit and
// Cancel; Enter commits, Esc (cancelCommitForm) or Cancel closes the field.
function commitBar(hunk, actions) {
  const status = h('span', { class: 'rd-commit-status', role: 'status', 'aria-live': 'polite' });
  const buttons = h('span', { class: 'rd-commit-buttons' },
    h('button', { type: 'button', class: 'rd-commit-hunk', title: 'Commit this change in the source repository',
                  onclick: () => open(hunk) }, 'Commit'),
    ' ',
    h('button', { type: 'button', class: 'rd-commit-file', title: 'Commit every change of this file in the source repository',
                  onclick: () => open(null) }, 'Commit file'));
  const bar = h('div', { class: 'rd-commit-bar' }, buttons, status);
  function open(which) {
    status.textContent = ''; status.className = 'rd-commit-status';
    const input = h('input', { type: 'text', class: 'rd-commit-message', 'aria-label': 'Commit message', maxlength: '2000' });
    input.value = `Review desk: ${which ? hunkRef(actions.path, which) : actions.path}`;
    const submit = h('button', { type: 'submit', class: 'rd-commit-go' }, which ? 'Commit' : 'Commit file');
    const form = h('form', { class: 'rd-commit-form' }, input, submit,
      h('button', { type: 'button', class: 'rd-commit-cancel', onclick: () => cancel(bar) }, 'Cancel'));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (!input.value.trim()) { input.focus(); return; }
      submit.disabled = input.disabled = true;
      status.textContent = 'Committing…';
      try {
        const out = await actions.commit(which, input.value);
        form.remove();
        status.textContent = `Committed ${out.short}`;
        status.classList.add('done');
        setTimeout(() => actions.done(), 1500);
      } catch (e) {
        submit.disabled = input.disabled = false;
        status.textContent = e.message;
        status.classList.add('error');
        input.focus();
      }
    });
    buttons.hidden = true;
    bar.insertBefore(form, status);
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }
  return bar;
}

function cancel(bar) {
  const form = bar.querySelector('.rd-commit-form');
  if (!form) return false;
  form.remove();
  bar.querySelector('.rd-commit-buttons').hidden = false;
  const status = bar.querySelector('.rd-commit-status');
  status.textContent = ''; status.className = 'rd-commit-status';
  bar.querySelector('.rd-commit-hunk').focus();
  return true;
}

// Esc: closes an open commit message field inside `view` first. -> true when it did
export function cancelCommitForm(view) {
  const bar = view && view.querySelector('.rd-commit-bar');
  return !!bar && cancel(bar);
}

// A line's text as text nodes, the changed [start, end) ranges (from the server,
// reviewdesk/diff.py spans) wrapped in <span class="rd-diff-word">.
function marked(text, ranges) {
  const out = [];
  let at = 0;
  for (const [a, b] of ranges || []) {
    if (a < at || b <= a || b > text.length) continue;
    if (a > at) out.push(text.slice(at, a));
    out.push(h('span', { class: 'rd-diff-word' }, text.slice(a, b)));
    at = b;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}

// The old and new lines of a hunk, naming the base, with a close button (and with
// `actions`, the commit buttons).
export function changeView(hunk, base, close, actions) {
  const lines = (list, cls, sign, spans) => list.map((text, i) =>
    h('div', { class: 'rd-diff-line ' + cls }, h('span', { class: 'sign', 'aria-hidden': 'true' }, sign),
      h('span', { class: 'text' }, text ? marked(text, spans && spans[i]) : ' ')));
  return h('div', { class: 'rd-diff-view ' + hunk.kind, role: 'region', tabindex: '-1',
                    'aria-label': `${WHAT[hunk.kind]} ${hunkLines(hunk)}, against ${base}` },
    h('div', { class: 'rd-diff-head' },
      h('span', {}, `${WHAT[hunk.kind]} · ${hunkLines(hunk)} · against `, h('code', {}, base)),
      h('button', { type: 'button', class: 'rd-diff-close', 'aria-label': 'Close the change', title: 'Close (Esc)', onclick: close }, '×')),
    hunk.old.length ? h('div', { class: 'rd-diff-old', role: 'group', 'aria-label': `Old text (${base})` }, lines(hunk.old, 'del', '−', hunk.old_spans)) : null,
    hunk.new.length ? h('div', { class: 'rd-diff-new', role: 'group', 'aria-label': 'New text' }, lines(hunk.new, 'ins', '+', hunk.new_spans)) : null,
    actions ? commitBar(hunk, actions) : null);
}

// the editor lines (0-based) a hunk marks; a deletion marks the line above it
function markedLines(hunk, lineCount) {
  if (hunk.kind !== 'deleted') return Array.from({ length: hunk.count }, (_, i) => hunk.start - 1 + i);
  return [Math.min(lineCount - 1, Math.max(0, hunk.start - 2))];
}

class DiffGutter {
  constructor(cm) {
    this.cm = cm;
    this.hunks = [];
    this.base = 'HEAD';
    this.open = null;          // {hunk, widget}
    cm.setOption('gutters', [...cm.getOption('gutters').filter((g) => g !== GUTTER && g !== 'CodeMirror-linenumbers'),
      GUTTER, 'CodeMirror-linenumbers']);
    cm.on('gutterClick', (_cm, line, gutter) => {
      if (gutter !== GUTTER) return;
      const marker = (cm.lineInfo(line).gutterMarkers || {})[GUTTER];
      if (marker && marker.hunk) this.toggle(marker.hunk);
    });
    cm.on('swapDoc', () => this.close());
    cm.addKeyMap({ 'Alt-D': () => this.toggleAt(cm.getCursor().line) });
    this.onKey = (ev) => {
      if (ev.key !== 'Escape' || !this.open) return;
      ev.preventDefault(); ev.stopPropagation();
      if (!cancelCommitForm(this.open.node)) this.close();
    };
  }

  // actions: the commit buttons' {path, commit, done}, or null (no commit against this base)
  set(hunks, base, actions) {
    this.close();
    const cm = this.cm;
    this.hunks = hunks;
    this.base = base;
    this.actions = actions || null;
    cm.clearGutter(GUTTER);
    for (const hunk of hunks) {
      for (const line of markedLines(hunk, cm.lineCount())) {
        if (line >= cm.lineCount()) continue;
        const top = hunk.kind === 'deleted' && hunk.start === 1;
        const mark = h('div', { class: `rd-diff-mark ${hunk.kind}${top ? ' top' : ''}`, dataset: { line: hunk.start },
                                title: `${WHAT[hunk.kind]} against ${hunk.base || base}: click (or Alt+D) to show the change` });
        mark.hunk = hunk;
        cm.setGutterMarker(line, GUTTER, mark);
      }
    }
  }

  toggleAt(line) {
    const hunk = this.hunks.find((x) => markedLines(x, this.cm.lineCount()).includes(line));
    if (hunk) this.toggle(hunk);
  }

  toggle(hunk) {
    const same = this.open && this.open.hunk === hunk;
    this.close();
    if (same) return;
    const cm = this.cm;
    const marked = markedLines(hunk, cm.lineCount());
    const line = marked[marked.length - 1];
    const above = hunk.kind === 'deleted' && hunk.start === 1;
    const node = changeView(hunk, hunk.base || this.base, () => { this.close(); cm.focus(); }, 'actions' in hunk ? hunk.actions : this.actions);
    const widget = cm.addLineWidget(line, node, { coverGutter: false, noHScroll: true, above });
    this.open = { hunk, widget, node };
    document.addEventListener('keydown', this.onKey, true);
    const end = cm.charCoords({ line, ch: 0 }, 'local').bottom + node.offsetHeight;
    cm.scrollIntoView({ top: cm.charCoords({ line: marked[0], ch: 0 }, 'local').top, bottom: end }, 20);
  }

  close() {
    if (!this.open) return;
    this.open.widget.clear();
    this.open = null;
    document.removeEventListener('keydown', this.onKey, true);
  }
}

const GAP = 6;      // points between the text and the bar
const WIDTH = 2.5;  // bar width in points

class ChangeBars {
  constructor(pdf) {
    this.pdf = pdf;
    this.bars = [];
    this.shown = null;
    this.pop = h('div', { class: 'change-pop', id: 'change-pop', popover: 'manual' });
    document.body.append(this.pop);
    pdf.bus.on('pagerendered', () => this.draw());
    pdf.bus.on('scalechanging', () => { this.close(); setTimeout(() => this.draw(), 0); });
    this.onKey = (ev) => {
      if (ev.key !== 'Escape' || !this.shown) return;
      ev.preventDefault(); ev.stopPropagation();
      if (!cancelCommitForm(this.pop)) this.close(true);
    };
    this.onDown = (ev) => {
      if (this.shown && !this.pop.contains(ev.target) && !ev.target.closest('.change-bar')) this.close();
    };
  }

  // bars: [{hunk, base, path, actions, page, x, y, h}] in PDF points (actions: see DiffGutter.set)
  set(bars) {
    const shown = this.shown;
    this.bars = bars;
    this.close();
    this.draw();
    // keep the popover of the same hunk open across a redraw
    const again = shown && bars.findIndex((b) => b.path === shown.path && b.page === shown.page && b.hunk.start === shown.hunk.start);
    if (again >= 0 && shown) { const el = this.pdf.el.querySelector(`.change-bar[data-bar="${again}"]`); if (el) this.toggle(bars[again], el); }
  }

  draw() {
    for (const old of this.pdf.el.querySelectorAll('.change-bar')) old.remove();
    const scale = this.pdf.scale;
    const left = new Map();        // page -> the leftmost text of its bars: one margin line per page
    for (const b of this.bars) left.set(b.page, Math.min(left.has(b.page) ? left.get(b.page) : b.x, b.x));
    this.bars.forEach((bar, i) => {
      const page = this.pdf.pageEl(bar.page);
      if (!page) return;
      const el = h('button', { type: 'button', class: 'change-bar ' + bar.hunk.kind, dataset: { bar: i, file: bar.path, line: bar.hunk.start },
        'aria-label': `${WHAT[bar.hunk.kind]} in ${bar.path}, ${hunkLines(bar.hunk)}: show the old text`,
        title: `${WHAT[bar.hunk.kind]} against ${bar.base}: click to see the old text`,
        'aria-expanded': String(this.shown === bar), 'aria-controls': 'change-pop' });
      el.style.left = (Math.max(1, left.get(bar.page) - GAP - WIDTH) * scale) + 'px';
      el.style.top = (bar.y * scale) + 'px';
      el.style.width = (WIDTH * scale) + 'px';
      el.style.height = (Math.max(bar.h, 4) * scale) + 'px';
      el.addEventListener('click', (ev) => { ev.stopPropagation(); this.toggle(bar, el, ev.detail === 0); });
      el.addEventListener('dblclick', (ev) => ev.stopPropagation());
      page.appendChild(el);
    });
  }

  toggle(bar, el, byKey) {
    const same = this.shown === bar;
    this.close();
    if (same) return;
    this.shown = bar;
    this.from = el;
    el.setAttribute('aria-expanded', 'true');
    const view = changeView(bar.hunk, bar.base, () => this.close(true), bar.actions);
    this.pop.replaceChildren(view);
    const r = el.getBoundingClientRect();
    const width = Math.min(480, window.innerWidth - 16);
    this.pop.style.width = width + 'px';
    this.pop.showPopover();
    const height = this.pop.offsetHeight;
    this.pop.style.left = Math.max(8, Math.min(r.right + 8, window.innerWidth - width - 8)) + 'px';
    this.pop.style.top = Math.max(8, Math.min(r.top, window.innerHeight - height - 8)) + 'px';
    document.addEventListener('keydown', this.onKey, true);
    document.addEventListener('pointerdown', this.onDown, true);
    if (byKey) view.focus();
  }

  // refocus: put the focus back on the bar (closed from the keyboard or the button)
  close(refocus) {
    if (!this.shown) return;
    this.shown = null;
    for (const el of this.pdf.el.querySelectorAll('.change-bar[aria-expanded=true]')) el.setAttribute('aria-expanded', 'false');
    if (this.pop.matches(':popover-open')) this.pop.hidePopover();
    document.removeEventListener('keydown', this.onKey, true);
    document.removeEventListener('pointerdown', this.onDown, true);
    if (refocus && this.from && this.from.isConnected) this.from.focus();
  }
}

// app: {cm, pdf, S, api, places(item), hitlBase(path), pubLineOf(path, line)}.
// update() after anything that can change the files, their bases or their text.
export class DiffDesk {
  constructor(app) {
    this.app = app;
    this.gutter = new DiffGutter(app.cm);
    this.bars = new ChangeBars(app.pdf);
    this.cache = new Map();      // request key -> promise of the server's answer
    this.key = null;
    this.token = 0;
    this.timer = 0;
    app.cm.on('swapDoc', () => this.update());
  }

  // the base moved (HEAD): forget every answer and fetch again
  reset() {
    this.cache.clear();
    this.key = null;
    this.update();
  }

  update() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.refresh().catch(() => { /* shown as no change */ }), 0);
  }

  // [{path, base, sha}]: the selected hitl item's files and the open file
  targets() {
    const { S, places, hitlBase } = this.app;
    const sel = S.selected;
    const item = sel && sel.kind === 'hitl' ? S.hitl.items.find((i) => i.id === sel.id) : null;
    const files = item ? places(item).map((p) => p.file) : [];
    if (S.current) files.push(S.current);
    const tree = (S.repo && S.repo.tree) || '';
    return [...new Set(files.filter((f) => f && S.files.has(f)))].map((path) => {
      const entry = S.docs.get(path);
      const base = (hitlBase && hitlBase(path)) || 'HEAD';
      const lines = base !== 'HEAD' && this.app.hitlLines ? this.app.hitlLines(path) : null;
      return { path, base, lines, sha: entry ? entry.sha : tree };
    });
  }

  async refresh() {
    const { S } = this.app;
    if (!S.project || !S.manifest) return;
    const list = this.targets();
    const key = JSON.stringify([S.project, S.manifest.bundle_id, S.current, list]);
    if (key === this.key) return;
    this.key = key;
    const token = ++this.token;
    const results = await Promise.all(list.map((t) => this.fetch(t)));
    if (token !== this.token) return;
    const open = results.find((r) => r.path === S.current);
    this.gutter.set(open ? open.hunks : [], open ? open.base : 'HEAD', open ? open.actions : null);
    this.bars.set(results.flatMap((r) => this.barsOf(r)));
  }

  // the item's base for its own lines (t.lines), HEAD for the rest of the file
  fetch(t) {
    if (!t.lines) return this.fetchOne(t);
    const near = (hunk) => {
      const from = hunk.kind === 'deleted' ? hunk.start - 1 : hunk.start;
      const to = hunk.kind === 'deleted' ? hunk.start : hunk.start + hunk.count - 1;
      return t.lines.some(([a, b]) => from <= b && to >= a);
    };
    return Promise.all([this.fetchOne(t), this.fetchOne({ ...t, base: 'HEAD', lines: null })]).then(([mine, head]) => {
      const hunks = [...mine.hunks.filter(near).map((hunk) => ({ ...hunk, base: mine.base, actions: mine.actions })),
                     ...head.hunks.filter((hunk) => !near(hunk)).map((hunk) => ({ ...hunk, base: head.base, actions: head.actions }))]
        .sort((a, b) => a.start - b.start);
      return { ...mine, hunks };
    });
  }

  fetchOne(t) {
    const { S, api } = this.app;
    const key = JSON.stringify([S.project, S.manifest.bundle_id, t]);
    if (!this.cache.has(key)) {
      const url = `/api/p/${S.project}/diff?path=${encodeURIComponent(t.path)}&base=${encodeURIComponent(t.base)}`;
      this.cache.set(key, api(url).catch((e) => { this.cache.delete(key); return { hunks: [], error: e.message }; }));
    }
    return this.cache.get(key).then((data) => {
      const rev = data.rev || '';
      const base = !rev || rev.startsWith(t.base) ? t.base : `${t.base} (${rev.slice(0, 8)})`;
      return { path: t.path, base, hunks: data.hunks || [], lineMap: data.line_map,
               actions: data.can_commit ? this.actions(t.path) : null };
    });
  }

  // the commit buttons of a file's hunks: POST /api/p/P/commit in the source repository;
  // done() refetches, so HEAD has moved and the committed marks go
  actions(path) {
    const { S, api } = this.app;
    return {
      path,
      commit: (hunk, message) => api(`/api/p/${S.project}/commit`, hunk ? { path, hunk, message } : { path, all: true, message }),
      done: () => { this.cache.clear(); this.key = null; this.update(); },
    };
  }

  // a saved line of the file -> its line in the file the PDF was built from
  pubLine(r, line) {
    const { S, pubLineOf } = this.app;
    if (S.docs.has(r.path)) return pubLineOf(r.path, line);
    const map = r.lineMap;
    if (!map) return line;
    for (let n = Math.min(line, map.length - 1); n >= 1; n--) if (map[n]) return map[n];
    return 1;
  }

  // one bar per hunk and page, spanning the SyncTeX rects of the hunk's lines
  barsOf(r) {
    const sync = this.app.S.sync, out = [];
    for (const hunk of r.hunks) {
      const from = hunk.kind === 'deleted' ? Math.max(1, hunk.start - 1) : hunk.start;
      const to = hunk.kind === 'deleted' ? from : hunk.start + hunk.count - 1;
      const lo = this.pubLine(r, from), hi = Math.max(lo, this.pubLine(r, to));
      const byPage = new Map();
      for (let line = lo; line <= hi; line++) {
        for (const rect of sync.forward(r.path, line, 0)) {
          if (rect.line < lo || rect.line > hi) continue;
          const b = byPage.get(rect.page) || { hunk, base: hunk.base || r.base, path: r.path, actions: 'actions' in hunk ? hunk.actions : r.actions, page: rect.page, x: rect.x, y: rect.y, bottom: rect.y + rect.h };
          b.x = Math.min(b.x, rect.x); b.y = Math.min(b.y, rect.y); b.bottom = Math.max(b.bottom, rect.y + rect.h);
          byPage.set(rect.page, b);
        }
      }
      for (const b of byPage.values()) out.push({ ...b, h: b.bottom - b.y });
    }
    return out;
  }
}
