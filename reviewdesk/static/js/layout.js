// Review desk: the pane layout (like Overleaf's). Which panes are shown, their
// widths and draggable dividers between the shown panes. The
// layout is remembered per browser in localStorage when that is allowed; the
// page works the same without it.
//
// A pane is a `.pane[data-pane=ID]` child of the root, in the order of PANES.
// Its width is a flex weight (`--grow`), so hiding a pane hands its space to
// the others and showing it again takes back the same share.

export const PANES = ['files', 'plan', 'editor', 'pdf', 'side'];
const LABELS = { files: 'file explorer', plan: 'plan tree', editor: 'source editor', pdf: 'PDF',
                 side: 'comments and items to decide' };
const DEFAULT_VISIBLE = ['plan', 'editor', 'pdf', 'side'];
const DEFAULT_WEIGHTS = { files: 0.7, plan: 1.1, editor: 1.6, pdf: 1.7, side: 1.1 };
import { viewGet, viewSet } from './viewstate.js';
import { setHidden, setAttr } from './dom.js';

const MIN = 140;        // px: the narrowest a pane gets by dragging
const STEP = 24;        // px per arrow key on a divider (Shift: four times)

export class Layout {
  // hooks: change({shown}), resized()
  constructor(root, hooks) {
    this.root = root;
    this.hooks = hooks || {};
    this.panes = {};
    this.wired = new WeakSet();   // the dividers with their listeners
    for (const id of PANES) this.panes[id] = root.querySelector(`.pane[data-pane="${id}"]`);
    this.visible = new Set(DEFAULT_VISIBLE);
    this.weights = { ...DEFAULT_WEIGHTS };
    this.load();
    for (const b of document.querySelectorAll('.pane-toggle')) {
      b.addEventListener('click', () => this.toggle(b.dataset.pane));
    }
    for (const b of document.querySelectorAll('.pane-close')) {
      b.addEventListener('click', () => {
        const id = b.dataset.pane;
        this.hide(id);
        // keep the keyboard focus somewhere useful: on the button that brings the pane back
        const toggle = document.querySelector(`.pane-toggle[data-pane="${id}"]`);
        if (toggle) toggle.focus();
      });
    }
    this.render(new Set(this.visible));
    this.ready = true;           // hooks run from here on, not for the first render
  }

  isShown(id) { return this.visible.has(id); }

  show(id) { if (!this.visible.has(id)) this.set([...this.visible, id]); }
  hide(id) { if (this.visible.has(id)) this.set([...this.visible].filter((p) => p !== id)); }
  toggle(id) { if (this.visible.has(id)) this.hide(id); else this.show(id); }

  set(list) {
    const before = new Set(this.visible);
    this.visible = new Set(PANES.filter((p) => list.includes(p) && this.panes[p]));
    this.render(before);
    this.save();
  }

  render(before) {
    for (const id of PANES) {
      const el = this.panes[id];
      if (!el) continue;
      setHidden(el, !this.visible.has(id));
      this.grow(id);
    }
    for (const b of document.querySelectorAll('.pane-toggle')) {
      setAttr(b, 'aria-pressed', String(this.visible.has(b.dataset.pane)));
    }
    const empty = this.root.querySelector('#no-panes');
    if (empty) setHidden(empty, this.visible.size > 0);
    this.drawDividers();
    const shown = PANES.filter((p) => this.visible.has(p) && !before.has(p));
    if (this.ready && this.hooks.change) this.hooks.change({ shown });
  }

  // the server renders the weights in the page: nothing is written when the pane has its weight
  grow(id) {
    const w = String(this.weights[id]);
    if (this.panes[id].style.getPropertyValue('--grow') !== w) this.panes[id].style.setProperty('--grow', w);
  }

  width(id) { return this.panes[id].getBoundingClientRect().width; }

  // The server renders the dividers of the layout it renders (viewhtml.py): when they are the ones
  // to draw they stay, only wired; otherwise they are made again.
  drawDividers() {
    const shown = PANES.filter((p) => this.visible.has(p) && this.panes[p]);
    const old = [...this.root.querySelectorAll(':scope > .vsplit')];
    const same = old.length === shown.length - 1 && old.every((bar, i) => bar.dataset.left === shown[i] && bar.dataset.right === shown[i + 1]
      && bar.nextElementSibling === this.panes[shown[i + 1]]);
    if (!same) for (const bar of old) bar.remove();
    for (let i = 1; i < shown.length; i++) {
      const a = shown[i - 1], b = shown[i];
      let bar = same ? old[i - 1] : null;
      if (!bar) {
        bar = document.createElement('div');
        bar.className = 'vsplit';
        bar.tabIndex = 0;
        bar.setAttribute('role', 'separator');
        bar.setAttribute('aria-orientation', 'vertical');
        bar.setAttribute('aria-label', `Resize the ${LABELS[a]} and the ${LABELS[b]}`);
        bar.setAttribute('aria-valuemin', '0');
        bar.setAttribute('aria-valuemax', '100');
        bar.title = 'Drag to resize, or focus and use the arrow keys';
        bar.dataset.left = a;
        bar.dataset.right = b;
        this.panes[b].before(bar);
      }
      this.value(bar);
      if (this.wired.has(bar)) continue;
      this.wired.add(bar);
      bar.addEventListener('pointerdown', (ev) => this.drag(ev, bar));
      bar.addEventListener('keydown', (ev) => {
        if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
        ev.preventDefault();
        const step = (ev.shiftKey ? 4 : 1) * STEP * (ev.key === 'ArrowLeft' ? -1 : 1);
        this.resize(a, b, step, this.width(a), this.width(b));
        this.save();
        if (this.hooks.resized) this.hooks.resized();
      });
    }
  }

  value(bar) {
    const a = this.weights[bar.dataset.left], b = this.weights[bar.dataset.right];
    setAttr(bar, 'aria-valuenow', String(Math.round(100 * a / (a + b))));
  }

  // Move the border between panes a and b by dx pixels from widths wa and wb;
  // the two weights keep their sum, so no other pane moves.
  resize(a, b, dx, wa, wb) {
    const total = wa + wb;
    if (total < 2 * MIN) return;
    const na = Math.max(MIN, Math.min(total - MIN, wa + dx));
    const sum = this.weights[a] + this.weights[b];
    this.weights[a] = sum * na / total;
    this.weights[b] = sum - this.weights[a];
    this.grow(a); this.grow(b);
    for (const bar of this.root.querySelectorAll(':scope > .vsplit')) this.value(bar);
  }

  drag(ev, bar) {
    if (ev.button !== 0) return;
    ev.preventDefault();
    const a = bar.dataset.left, b = bar.dataset.right;
    const wa = this.width(a), wb = this.width(b), start = ev.clientX;
    bar.setPointerCapture(ev.pointerId);
    bar.classList.add('dragging');
    const move = (e) => this.resize(a, b, e.clientX - start, wa, wb);
    const up = () => {
      bar.removeEventListener('pointermove', move);
      bar.removeEventListener('pointerup', up);
      bar.removeEventListener('pointercancel', up);
      bar.classList.remove('dragging');
      this.save();
      if (this.hooks.resized) this.hooks.resized();
    };
    bar.addEventListener('pointermove', move);
    bar.addEventListener('pointerup', up);
    bar.addEventListener('pointercancel', up);
  }

  save() {
    viewSet({ layout: { visible: [...this.visible], weights: this.weights } }, { now: true });
  }

  load() {
    const data = viewGet('layout');
    if (!data) return;
    if (Array.isArray(data.visible)) this.visible = new Set(PANES.filter((p) => data.visible.includes(p)));
    for (const p of PANES) {
      const w = Number(data.weights && data.weights[p]);
      if (w > 0.01 && w < 100) this.weights[p] = w;
    }
  }
}
