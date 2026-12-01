// Selection comment: selecting text in the source editor or in the PDF's text layer
// shows a small comment icon just above the selection's end (like Google Docs). A
// click on it, or Ctrl+Alt+M, opens the comment composer for that selection: source
// lines with the selected text as the quote, or the PDF spot where the selection
// starts with its text. A comment that mentions @claude is queued as any other.
// Beside it, a sparkles icon (or Ctrl+Alt+A) opens the same composer as a chat with
// Claude: what is sent goes to Claude's queue without an @claude mention.
// The icon hides when the selection collapses, when its end scrolls out of view,
// on Esc, and once the composer opens. An editor selection counts only while the
// editor has the focus (a jump that selects lines programmatically shows no icon).
import { h } from './dom.js';

const SIZE = 26;   // the icon's size in CSS pixels
const GAP = 4;     // between the two icons
// the comment glyph; also the resolved comment's mark (commentmarks.js) and the PDF comment pins (pdfview.js)
export const ICON = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">' +
  '<path fill="currentColor" d="M4 3h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/>' +
  '<path stroke="var(--panel)" stroke-width="2" stroke-linecap="round" d="M12 7v7M8.5 10.5h7"/></svg>';
// sparkles, the usual mark of an AI assistant: the "Ask Claude" button and the Claude-chat badge (main.js)
const star = (x, y, r) => `M${x} ${y - r}Q${x} ${y} ${x + r} ${y}Q${x} ${y} ${x} ${y + r}Q${x} ${y} ${x - r} ${y}Q${x} ${y} ${x} ${y - r}Z`;
export const SPARKLES = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">' +
  `<path fill="currentColor" d="${star(10, 13, 8)}${star(18.5, 5, 4)}${star(19.5, 18.5, 2.5)}"/></svg>`;

// app: {cm, pdf, S, compose(sel)}
export class SelComment {
  constructor(app) {
    this.app = app;
    this.owner = null;         // 'editor' | 'pdf' | null: whose selection the icon belongs to
    this.btn = h('button', { type: 'button', class: 'sel-comment', hidden: true,
      'aria-label': 'Comment on the selection (Ctrl+Alt+M)', title: 'Comment on the selection (Ctrl+Alt+M); mention @claude to ask Claude' });
    this.btn.innerHTML = ICON;
    // keep the selection (and the editor's focus) when the icon is pressed
    this.btn.addEventListener('mousedown', (ev) => ev.preventDefault());
    this.btn.addEventListener('click', () => this.open());
    this.ask = h('button', { type: 'button', class: 'sel-comment sel-ask', hidden: true,
      'aria-label': 'Ask Claude about the selection (Ctrl+Alt+A)', title: 'Ask Claude (Ctrl+Alt+A)' });
    this.ask.innerHTML = SPARKLES;
    this.ask.addEventListener('mousedown', (ev) => ev.preventDefault());
    this.ask.addEventListener('click', () => this.open({ ask: true }));
    document.body.append(this.btn, this.ask);
    const { cm, pdf } = app;
    cm.on('cursorActivity', () => this.fromEditor());
    cm.on('focus', () => this.fromEditor());
    cm.on('scroll', () => { if (this.owner === 'editor') this.fromEditor(); });
    cm.on('swapDoc', () => { if (this.owner === 'editor') this.hide(); });
    let down = false;
    pdf.box.addEventListener('pointerdown', () => { down = true; });
    document.addEventListener('pointerup', () => { if (down) { down = false; setTimeout(() => this.fromPdf(), 0); } });
    pdf.box.addEventListener('keyup', (ev) => { if (ev.shiftKey) this.fromPdf(); });
    pdf.box.addEventListener('scroll', () => { if (this.owner === 'pdf') this.fromPdf(); }, { passive: true });
    document.addEventListener('selectionchange', () => {
      if (this.owner === 'pdf' && !this.pdfRange()) this.hide();
    });
    window.addEventListener('resize', () => this.place());
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && !this.btn.hidden) { this.hide(); return; }
      const key = (k) => ev.code === 'Key' + k || ev.key.toUpperCase() === k;
      if (ev.ctrlKey && ev.altKey && !ev.shiftKey && !ev.metaKey && (key('M') || key('A'))) {
        const ask = key('A');
        const what = this.owner || (cm.hasFocus() && cm.somethingSelected() ? 'editor' : this.pdfRange() ? 'pdf' : null);
        if (!what) return;
        ev.preventDefault();
        this.owner = what;
        setTimeout(() => this.open({ ask }), 0);   // after the key event, so the editor keeps no hold on the focus
      }
    }, true);
  }

  get visible() { return !this.btn.hidden; }

  hide() { this.btn.hidden = true; this.ask.hidden = true; this.owner = null; }

  // the visible area an icon may sit in: the editor's scroller or the PDF pane
  areaOf(owner) {
    const el = owner === 'editor' ? this.app.cm.getScrollerElement() : this.app.pdf.box;
    return el.getBoundingClientRect();
  }

  // show the icons above the point (x, y) in window coordinates, or hide them when off the area:
  // the comment icon centred on x, the sparkles just right of it
  show(owner, x, y) {
    const a = this.areaOf(owner);
    if (!a.width || y < a.top - 2 || y > a.bottom + 2 || x < a.left - 2 || x > a.right + 2) { this.hide(); return; }
    this.owner = owner;
    const left = Math.max(a.left, Math.min(x - SIZE / 2, a.right - 2 * SIZE - GAP)), top = Math.max(a.top, y - SIZE - 4);
    this.btn.hidden = false;
    this.btn.style.left = left + 'px';
    this.btn.style.top = top + 'px';
    this.ask.hidden = false;
    this.ask.style.left = left + SIZE + GAP + 'px';
    this.ask.style.top = top + 'px';
  }

  place() { if (this.owner === 'editor') this.fromEditor(); else if (this.owner === 'pdf') this.fromPdf(); }

  fromEditor() {
    const { cm, S } = this.app;
    if (!S.current || !cm.hasFocus() || !cm.somethingSelected()) { if (this.owner === 'editor') this.hide(); return; }
    const end = cm.cursorCoords(cm.getCursor('to'), 'window');
    this.show('editor', end.left, end.top);
  }

  // the selection's range when it is a non-empty selection inside the PDF's text layer
  pdfRange() {
    const s = window.getSelection();
    if (!s || s.isCollapsed || !s.rangeCount || !s.toString().trim()) return null;
    const r = s.getRangeAt(0);
    const node = (n) => (n.nodeType === 1 ? n : n.parentElement);
    const a = node(r.startContainer), b = node(r.endContainer);
    if (!a || !b || !a.closest('#pdf .textLayer') || !b.closest('#pdf .textLayer')) return null;
    return r;
  }

  fromPdf() {
    const r = this.pdfRange();
    if (!r) { if (this.owner === 'pdf') this.hide(); return; }
    const rects = [...r.getClientRects()].filter((x) => x.width > 0);
    const last = rects[rects.length - 1] || r.getBoundingClientRect();
    this.show('pdf', last.right, last.top);
  }

  // the composer for the selection the icons belong to; opts.ask: a chat with Claude
  open(opts = {}) {
    const { cm, S, compose, pdf } = this.app;
    const owner = this.owner;
    if (owner === 'editor') {
      if (!S.current || !cm.somethingSelected()) { this.hide(); return; }
      const from = cm.getCursor('from'), to = cm.getCursor('to');
      let last = to.line;
      if (to.line > from.line && to.ch === 0) last--;
      // the quote's place in the editor's copy of the file, and which copy that is (the server
      // refuses the comment unless it is the saved file: no guessing where the text is)
      const raw = cm.getSelection(), quote = raw.trim(), lead = raw.length - raw.trimStart().length;
      const at = cm.posFromIndex(cm.indexFromPos(from) + lead), entry = S.docs.get(S.current);
      const sel = { kind: 'source', file: S.current, line: at.line + 1, ch: at.ch, end_line: last + 1, quote,
                    sha: entry && entry.sha, dirty: !entry || entry.dirty, ...(opts.ask ? { ask: true } : {}) };
      this.hide();
      compose(sel);
    } else if (owner === 'pdf') {
      const r = this.pdfRange();
      if (!r) { this.hide(); return; }
      const first = [...r.getClientRects()].find((x) => x.width > 0) || r.getBoundingClientRect();
      const node = r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentElement;
      const pageEl = node.closest('.page'), box = pageEl.getBoundingClientRect();
      const sel = { kind: 'pdf', page: Number(pageEl.dataset.pageNumber), x: (first.left - box.left) / pdf.scale,
                    y: (first.top - box.top) / pdf.scale, quote: r.toString().replace(/\s+/g, ' ').trim().slice(0, 1000),
                    ...(opts.ask ? { ask: true } : {}) };
      this.hide();
      compose(sel);
    }
  }
}
