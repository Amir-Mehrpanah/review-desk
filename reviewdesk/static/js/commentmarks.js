// Comment marks in the editor: the text an open source comment is anchored to gets a
// light blue background (CodeMirror markText); a resolved one gets no highlight but a
// small grey comment glyph (the selection-comment icon, selcomment.js) at the end of its
// text (a bookmark). Hovering either shows the thread's messages in a small popover; a
// click opens the thread in the sidebar.
// The range is the one the server mapped the anchor to in the saved file (t.at: line, ch,
// end_line, end_ch): the edges of its text followed through each edit. Nothing is
// searched for; a comment all of whose text was deleted is removed with it (the
// server no longer lists it).
import { h } from './dom.js';
import { ICON } from './selcomment.js';

const BRIEF = 200;     // characters of a message in the popover
const SHOWN = 3;       // messages in the popover

// Resolved threads keep their grey glyph whatever the comments tab's "open only" filter.
// app: {cm, S, open(id)}
export class CommentMarks {
  constructor(app) {
    this.app = app;
    this.marks = [];
    this.pop = h('div', { id: 'cmt-pop', class: 'cmt-pop', role: 'tooltip', hidden: true });
    this.pop.addEventListener('mouseenter', () => clearTimeout(this.hideTimer));
    this.pop.addEventListener('mouseleave', () => this.hideSoon());
    document.body.append(this.pop);
    const wrap = app.cm.getWrapperElement();
    wrap.addEventListener('mouseover', (ev) => {
      const el = ev.target.closest('.rd-cmt, .rd-cmt-icon');
      if (el) this.show(el); else this.hideSoon();
    });
    wrap.addEventListener('mouseleave', () => this.hideSoon());
    // a plain click (no selection made) on highlighted text opens its thread
    wrap.addEventListener('click', (ev) => {
      const el = ev.target.closest('.rd-cmt, .rd-cmt-icon');
      if (!el || ev.button !== 0 || app.cm.somethingSelected()) return;
      this.hide();
      app.open(el.dataset.thread);
    });
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !this.pop.hidden) this.hide(); });
  }

  // the editor range of a thread in the open file, or null
  range(t) {
    const { cm, S } = this.app;
    if (t.anchor.type !== 'source' || t.anchor.file !== S.current || !t.at) return null;
    const last = cm.lineCount() - 1;
    const lo = Math.min(t.at.line - 1, last), hi = Math.min(Math.max(t.at.end_line || t.at.line, t.at.line) - 1, last);
    const from = { line: lo, ch: t.at.ch || 0 }, to = { line: hi, ch: t.at.end_ch || 0 };
    if (t.at.ch == null) return { from: { line: lo, ch: 0 }, to: { line: hi, ch: cm.getLine(hi).length } };
    return { from, to };
  }

  draw() {
    const { cm, S } = this.app;
    for (const m of this.marks) m.clear();
    this.marks = [];
    if (!S.current || S.commentsHidden) return;   // the Comments toggle
    for (const t of S.threads || []) {
      const r = this.range(t);
      if (!r) continue;
      if (t.status === 'resolved') {
        const icon = h('span', { class: 'rd-cmt-icon', role: 'img', 'aria-label': 'Resolved comment', dataset: { thread: t.id } });
        icon.innerHTML = ICON;
        this.marks.push(cm.setBookmark(r.to, { widget: icon, insertLeft: true }));
      } else {
        this.marks.push(cm.markText(r.from, r.to, { className: 'rd-cmt', attributes: { 'data-thread': t.id } }));
      }
    }
  }

  show(el) {
    clearTimeout(this.hideTimer);
    const t = (this.app.S.threads || []).find((x) => x.id === el.dataset.thread);
    if (!t) return;
    if (this.pop.hidden || this.pop.dataset.thread !== t.id) {
      const msgs = t.messages.slice(0, SHOWN);
      this.pop.dataset.thread = t.id;
      this.pop.replaceChildren(...[
        ...msgs.map((m) => h('p', {}, h('b', {}, m.author + ': '), m.text.length > BRIEF ? m.text.slice(0, BRIEF) + '…' : m.text)),
        t.messages.length > SHOWN ? h('p', { class: 'muted small' }, `+${t.messages.length - SHOWN} more`) : null,
        h('p', { class: 'muted small' }, (t.status === 'resolved' ? 'Resolved · ' : '') + 'click to open the thread')].filter(Boolean));
      this.pop.hidden = false;
    }
    const r = el.getBoundingClientRect(), w = this.pop.offsetWidth, ht = this.pop.offsetHeight;
    this.pop.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.pop.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  hideSoon() { clearTimeout(this.hideTimer); this.hideTimer = setTimeout(() => this.hide(), 250); }

  hide() { clearTimeout(this.hideTimer); this.pop.hidden = true; }
}
