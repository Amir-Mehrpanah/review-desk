// Plan-status marks beside the text: the status icon of the plan pane (green tick
// done, half circle trial, ...) at the place of each plan node and goal-tree node.
// - Editor: a CodeMirror gutter (`rd-status`, left of the diff gutter and the line
//   numbers) marks the node's line: a plan node placed by its \label, its heading or
//   its paragraph's marker (plan.json source.how "label", "heading" or "marker": the
//   paragraph's first line; inherited places get no mark), a goal-tree node at its
//   marker line `% wf:<doc>:<node>`.
// - PDF: a small button in the left margin of the page, level with the node's exact
//   place only: a plan node's line's SyncTeX boxes, or, for a \label line that typesets
//   nothing, that label's place from the build (labels.json); a goal-tree node's text
//   line, the line right after its marker. No other line stands in: a node without an
//   exact place has no PDF mark. It sits left of the diff change bars (diff.js puts them
//   6 + 2.5 pt left of the leftmost changed text; these go 11 pt left of the page's
//   leftmost text).
// The title says node, status and note; a click selects the node as the plan pane
// does, but keeps the layout (a hidden pane stays hidden). A toolbar toggle hides the
// marks; the choice is remembered per browser (`rd-status-marks`).
// Status edit: a right-click on a mark (or, on a focused PDF mark, the context-menu key
// or Shift+F10) opens `statusMenu`, the list of statuses; the plan pane's status icons
// and the detail panel's status chip open the same menu (main.js). The pick goes to
// app.editStatus(sel, status), which posts it (the server runs the plans tool or the
// store tool) and rereads the plan.
import { h } from './dom.js';

export const GUTTER = 'rd-status';
const KEY = 'rd-status-marks';
const SIZE = 11;     // icon size in PDF points (at least 12 px)
const GAP = 11;      // points between the page's leftmost text and the icon's right edge

const same = (a, b) => !!a && !!b && a.kind === b.kind && a.id === b.id && (a.doc || null) === (b.doc || null);

// app: {cm, pdf, S, select(sel), curLineOf(path, pubLine), placeOf(path, pubLine, labelKey) -> {rects},
//       planMark(n) -> [mark, cls], goalMark(n) -> [mark, cls], goalTitle(n)}
export class StatusMarks {
  constructor(app) {
    this.app = app;
    this.marks = [];
    this.key = null;
    this.on = true;
    try { this.on = localStorage.getItem(KEY) !== 'off'; } catch (e) { /* storage blocked: shown */ }
    this.button = document.getElementById('status-marks');
    if (this.button) this.button.addEventListener('click', () => this.toggle());
    const cm = app.cm;
    this.setGutter();
    cm.on('gutterClick', (_cm, line, gutter) => {
      if (gutter !== GUTTER) return;
      const marker = (cm.lineInfo(line).gutterMarkers || {})[GUTTER];
      if (marker && marker.marks) this.pick(marker.marks);
    });
    cm.on('gutterContextMenu', (_cm, line, gutter, ev) => {   // status edit
      if (gutter !== GUTTER) return;
      const marker = (cm.lineInfo(line).gutterMarkers || {})[GUTTER];
      if (!marker || !marker.marks) return;
      ev.preventDefault();
      const sel = this.app.S.selected, m = marker.marks.find((x) => same(x.sel, sel)) || marker.marks[0];
      this.menu(m, marker);
    });
    cm.on('swapDoc', () => this.drawGutter());
    app.pdf.bus.on('pagerendered', () => this.drawPdf());
    app.pdf.bus.on('scalechanging', () => setTimeout(() => this.drawPdf(), 0));
    this.showButton();
  }

  // the gutter is there only while the marks are shown, just left of the diff gutter and the line numbers
  setGutter() {
    const cm = this.app.cm;
    const rest = cm.getOption('gutters').filter((g) => g !== GUTTER);
    if (this.on) {
      let at = rest.findIndex((g) => g === 'rd-diff' || g === 'CodeMirror-linenumbers');
      if (at < 0) at = rest.length;
      rest.splice(at, 0, GUTTER);
    }
    cm.setOption('gutters', rest);
  }

  showButton() {
    if (!this.button) return;
    this.button.setAttribute('aria-pressed', String(this.on));
  }

  toggle() {
    this.on = !this.on;
    try { localStorage.setItem(KEY, this.on ? 'on' : 'off'); } catch (e) { /* private mode */ }
    this.showButton();
    this.setGutter();
    this.draw();
  }

  // After a new bundle (plan or goal trees republished), a redraw of the selection, or an edit.
  update() {
    const { S } = this.app;
    const key = S.manifest ? S.manifest.bundle_id : null;
    if (key !== this.key || S.plan !== this.plan || S.goals !== this.goals || S.sync !== this.sync || S.labels !== this.labels) {
      this.key = key; this.plan = S.plan; this.goals = S.goals; this.sync = S.sync; this.labels = S.labels;
      this.marks = this.compute();
    }
    this.draw();
  }

  draw() { this.drawGutter(); this.drawPdf(); }

  // [{sel, file, line (published), mark, cls, label, rect: {page, x, y, h} | null}]
  compute() {
    const { S, planMark, goalMark, goalTitle, placeOf } = this.app;
    const out = [];
    const rectOf = (file, line, key) => placeOf(file, line, key).rects[0] || null;
    for (const n of Object.values(S.plan.nodes || {})) {
      const src = n.source;
      if (!src || src.missing || !src.line || !S.files.has(src.file) || !['label', 'heading', 'marker'].includes(src.how)) continue;
      const [mark, cls] = planMark(n);
      // a heading, a marker's paragraph (its first line): its line's boxes; a \label: its line's boxes,
      // else (a line that typesets nothing) the label's place
      out.push({ sel: { kind: 'plan', id: n.id }, file: src.file, line: src.line, mark, cls,
                 label: [n.title, n.status || 'no status', n.note].filter(Boolean).join(' · '),
                 rect: rectOf(src.file, src.line, src.how === 'label' ? src.label : null) });
    }
    for (const d of S.goals.docs || []) {
      for (const n of Object.values(d.nodes)) {
        const src = n.source;
        if (!src || !src.line || !S.files.has(src.file)) continue;
        const [mark, cls] = goalMark(n);
        // the marker line `% wf:<doc>:<node>` typesets nothing; src.text: the text starts on the line right after it
        out.push({ sel: { kind: 'goal', doc: d.doc, id: n.id }, file: src.file, line: src.line, mark, cls,
                   label: [goalTitle(n), n.status || 'no status', `${d.doc}:${n.id}`].filter(Boolean).join(' · '),
                   rect: src.text ? rectOf(src.file, src.line + 1, null) : null });
      }
    }
    return out;
  }

  // a click on a mark: select its node; on a line or spot with several nodes, the next one
  pick(marks) {
    const sel = this.app.S.selected;
    const at = marks.findIndex((m) => same(m.sel, sel));
    this.app.select(marks[(at + 1) % marks.length].sel);
  }

  // status edit: the status menu for a mark's node, at `el`
  menu(m, el) { if (this.app.statusMenu) this.app.statusMenu(m.sel, el); }

  drawGutter() {
    const { cm, S, curLineOf } = this.app;
    cm.clearGutter(GUTTER);
    if (!this.on || !S.current) return;
    const byLine = new Map();
    for (const m of this.marks) {
      if (m.file !== S.current) continue;
      const at = curLineOf(m.file, m.line);
      if (!at) continue;   // that line of the last build is not in the file as it is now: no mark
      const line = Math.min(at, cm.lineCount()) - 1;
      if (!byLine.has(line)) byLine.set(line, []);
      byLine.get(line).push(m);
    }
    for (const [line, marks] of byLine) {
      const first = marks[0];
      const active = marks.some((m) => same(m.sel, S.selected));
      const el = h('div', { class: `rd-status-mark status ${first.cls}${marks.length > 1 ? ' multi' : ''}${active ? ' active' : ''}`,
                            title: marks.map((m) => m.label).join('\n') + '\nClick to select' + (marks.length > 1 ? ' (again: the next one)' : '') + '; right-click to change the status',
                            dataset: { kind: first.sel.kind, id: first.sel.id, doc: first.sel.doc || '', count: marks.length } }, first.mark);
      el.marks = marks;
      cm.setGutterMarker(line, GUTTER, el);
    }
  }

  // the leftmost text on page n (PDF points), from the SyncTeX index
  pageLeft(n) {
    const sync = this.app.S.sync;
    if (this.leftOf && this.leftOf.sync === sync && this.leftOf.map.has(n)) return this.leftOf.map.get(n);
    if (!this.leftOf || this.leftOf.sync !== sync) this.leftOf = { sync, map: new Map() };
    const flat = sync.pages[n - 1] || [];
    let left = Infinity;
    for (let i = 2; i < flat.length; i += 6) if (flat[i] > 0 && flat[i] < left) left = flat[i];
    left = Number.isFinite(left) ? left / sync.unit : 72;
    this.leftOf.map.set(n, left);
    return left;
  }

  drawPdf() {
    const { pdf, S } = this.app;
    const focused = document.activeElement && document.activeElement.closest && document.activeElement.closest('#pdf .status-mark');
    const refocus = focused && JSON.stringify([focused.dataset.kind, focused.dataset.doc, focused.dataset.id]);
    for (const old of pdf.el.querySelectorAll('.status-mark')) old.remove();
    if (!this.on) return;
    const scale = pdf.scale, size = Math.max(12, SIZE * scale);
    const placed = new Map();      // page -> [{y, slot}]: marks at the same height move further left
    const marks = this.marks.filter((m) => m.rect).sort((a, b) => a.rect.page - b.rect.page || a.rect.y - b.rect.y);
    for (const m of marks) {
      const page = pdf.pageEl(m.rect.page);
      if (!page) continue;
      const mid = (m.rect.y + m.rect.h / 2) * scale;
      const row = placed.get(m.rect.page) || [];
      let slot = 0;
      while (row.some((r) => r.slot === slot && Math.abs(r.mid - mid) < size)) slot++;
      row.push({ mid, slot }); placed.set(m.rect.page, row);
      const right = (this.pageLeft(m.rect.page) - GAP) * scale - slot * (size + 2);
      const el = h('button', { type: 'button', class: `status-mark status ${m.cls}${same(m.sel, S.selected) ? ' active' : ''}`,
        'aria-label': `${m.sel.kind === 'plan' ? 'Plan' : 'Goal-tree'} node ${m.label}: select it`, 'aria-haspopup': 'menu',
        title: m.label + '\nClick to select; right-click (or Shift+F10) to change the status',
        dataset: { kind: m.sel.kind, id: m.sel.id, doc: m.sel.doc || '' } }, m.mark);
      el.style.left = Math.max(1, right - size) + 'px';
      el.style.top = (mid - size / 2) + 'px';
      el.style.width = el.style.height = size + 'px';
      el.style.fontSize = Math.round(size * 0.72) + 'px';
      el.addEventListener('click', (ev) => { ev.stopPropagation(); this.app.select(m.sel); });
      el.addEventListener('dblclick', (ev) => ev.stopPropagation());
      el.addEventListener('contextmenu', (ev) => { ev.preventDefault(); ev.stopPropagation(); this.menu(m, el); });   // status edit
      el.addEventListener('keydown', (ev) => {   // status edit: the keyboard's context action
        if (ev.key === 'ContextMenu' || (ev.key === 'F10' && ev.shiftKey)) { ev.preventDefault(); this.menu(m, el); }
      });
      page.appendChild(el);
      // a redraw (the click itself selects and redraws) keeps the keyboard focus on the same mark
      if (refocus && refocus === JSON.stringify([m.sel.kind, m.sel.doc || '', m.sel.id])) el.focus({ preventScroll: true });
    }
  }
}

// Status edit: a small menu of statuses at `anchor` (an element). items: [{value, mark, cls}].
// Arrow keys, Home and End move, Enter or a click picks, Esc or a click outside closes;
// the focus goes back to `anchor` (or the element focused before) when it closes.
// -> the menu element (one at a time: opening another closes it).
let openMenu = null;
export function statusMenu(anchor, { label, items, current, pick }) {
  if (openMenu) openMenu.close();
  const back = document.activeElement;
  const buttons = items.map((it) => h('button', { type: 'button', role: 'menuitemradio', class: 'status-menu-item',
    'aria-checked': String(it.value === current), dataset: { status: it.value } },
    h('span', { class: `status ${it.cls}`, 'aria-hidden': 'true' }, it.mark), ' ', it.value));
  const el = h('div', { class: 'status-menu', role: 'menu', 'aria-label': label }, h('div', { class: 'status-menu-head' }, label), buttons);
  const close = (refocus = true) => {
    if (openMenu !== api) return;
    openMenu = null;
    el.remove();
    document.removeEventListener('mousedown', outside, true);
    window.removeEventListener('resize', onResize);
    const to = anchor && anchor.isConnected && anchor.focus ? anchor : back;
    if (refocus && to && to.focus) to.focus({ preventScroll: true });
  };
  const outside = (ev) => { if (!el.contains(ev.target)) close(false); };
  const onResize = () => close(false);
  const api = { el, close };
  el.addEventListener('click', (ev) => {
    const b = ev.target.closest('.status-menu-item');
    if (!b) return;
    ev.stopPropagation();
    close();
    if (b.dataset.status !== current) pick(b.dataset.status);
  });
  el.addEventListener('keydown', (ev) => {
    const at = buttons.indexOf(document.activeElement);
    const move = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: buttons.length - 1 }[ev.key];
    if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); }
    else if (ev.key === 'Tab') { ev.preventDefault(); close(); }
    else if (move !== undefined) { ev.preventDefault(); buttons[(move + buttons.length) % buttons.length].focus(); }
  });
  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect(), w = el.offsetWidth, ht = el.offsetHeight;
  el.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
  el.style.top = (r.bottom + ht + 4 < window.innerHeight ? r.bottom + 2 : Math.max(4, r.top - ht - 2)) + 'px';
  openMenu = api;
  setTimeout(() => document.addEventListener('mousedown', outside, true), 0);
  window.addEventListener('resize', onResize);
  (buttons.find((b) => b.dataset.status === current) || buttons[0]).focus({ preventScroll: true });
  return el;
}
