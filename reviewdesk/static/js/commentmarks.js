// Comment marks in the editor: the text an open source comment is anchored to gets a
// yellow background (CodeMirror markText); a resolved one gets no highlight but a
// small grey comment glyph (the selection-comment icon, selcomment.js) at the end of its
// text (a bookmark); one's own draft (a comment not yet posted) the same glyph as an
// outline only, at the same place. Holding the pointer on either for DELAY ms shows the thread's first
// message (its brief: the threads come without their messages, render.py mark_data) in a small popover; a click opens the thread in the sidebar. A comment pin in the PDF
// shows its label in the same popover after the same hold, at once on keyboard focus.
// The pointer can move into the popover without it closing.
// The range is the one the server mapped the anchor to in the saved file (t.at: line, ch,
// end_line, end_ch): the edges of its text followed through each edit. Nothing is
// searched for; a comment all of whose text was deleted is removed with it (the
// server no longer lists it).
import { h } from './dom.js';
import { ICON, ICON_OUTLINE } from './selcomment.js';

const DELAY = 2000;    // ms of hover before the popover shows (as citehover.js, grounding.js)

// Resolved threads keep their grey glyph whatever the comments tab's "open only" filter.
// app: {cm, S, open(id), pdf, delay}: delay, when given, replaces DELAY (the browser tests)
// blue only while Claude works on the thread (its request state, as render.comment_chip), yellow otherwise
export const isWorking = (t) => !!(t.request && t.request.state === 'working');

export class CommentMarks {
  constructor(app) {
    this.app = app;
    this.delay = app.delay || DELAY;
    this.marks = [];
    this.pop = h('div', { id: 'cmt-pop', class: 'cmt-pop', role: 'tooltip', hidden: true });
    this.pop.addEventListener('mouseenter', () => clearTimeout(this.hideTimer));
    this.pop.addEventListener('mouseleave', () => this.hideSoon());
    document.body.append(this.pop);
    const wrap = app.cm.getWrapperElement();
    wrap.addEventListener('mouseover', (ev) => {
      const el = ev.target.closest('.rd-cmt, .rd-cmt-icon');
      if (el) this.enter(el); else this.leave();
    });
    wrap.addEventListener('mouseleave', () => this.leave());
    // comment pins in the PDF (pdfview.js drawPins): the label in the popover
    if (app.pdf) {
      const el = app.pdf.el;
      el.addEventListener('mouseover', (ev) => { const pin = ev.target.closest && ev.target.closest('.pin'); if (pin) this.enter(pin); });
      el.addEventListener('mouseout', (ev) => {
        const pin = ev.target.closest && ev.target.closest('.pin');
        if (pin && !pin.contains(ev.relatedTarget)) this.leave();
      });
      el.addEventListener('focusin', (ev) => { const pin = ev.target.closest('.pin'); if (pin && pin.matches(':focus-visible')) { this.el = pin; this.show(pin); } });
      el.addEventListener('focusout', (ev) => { if (ev.target.closest('.pin')) this.hide(); });
      el.addEventListener('scroll', () => { if (!this.pop.hidden && this.el && this.el.classList.contains('pin')) this.hide(); }, true);
    }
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
    if (t.anchor.type !== 'source' || t.anchor.file !== S.current || !t.at || t.at.status === 'unplaced') return null;
    const last = cm.lineCount() - 1;
    const lo = Math.min(t.at.line - 1, last), hi = Math.min(Math.max(t.at.end_line || t.at.line, t.at.line) - 1, last);
    const from = { line: lo, ch: t.at.ch || 0 }, to = { line: hi, ch: t.at.end_ch || 0 };
    if (t.at.ch == null) return { from: { line: lo, ch: 0 }, to: { line: hi, ch: cm.getLine(hi).length } };
    return { from, to };
  }

  draw() {
    const { cm, S } = this.app;
    if (this.active === undefined) this.active = null;
    for (const m of this.marks) m.clear();
    this.marks = [];
    if (!S.current || S.commentsHidden) return;   // the Comments toggle
    for (const t of S.threads || []) {
      const r = this.range(t);
      if (!r) continue;
      if (t.status === 'resolved' || t.status === 'draft') {
        const draft = t.status === 'draft', working = isWorking(t), label = draft ? 'Draft comment' : 'Resolved comment';
        const icon = h('span', { class: 'rd-cmt-icon' + (draft ? ' draft' : '') + (working ? ' working' : '') + (t.id === this.active ? ' active' : ''), role: 'img', 'aria-label': label,
          title: draft ? label : null, dataset: { thread: t.id } });
        icon.innerHTML = draft ? ICON_OUTLINE : ICON;
        this.marks.push(cm.setBookmark(r.to, { widget: icon, insertLeft: true }));
      } else {
        this.marks.push(cm.markText(r.from, r.to, { className: 'rd-cmt' + (isWorking(t) ? ' working' : '') + (t.id === this.active ? ' active' : ''),
          attributes: { 'data-thread': t.id } }));
      }
    }
  }

  // the selected comment (as its PDF pin, main.js updatePins): its highlight, in the hue of its state (app.css .rd-cmt)
  // blue until a click elsewhere idles it; redrawn only when the selected one changes
  select(id) {
    if (id === this.active) return;
    this.active = id;
    this.draw();
  }

  // the pointer entered a mark or pin: the popover after DELAY ms, if it is still there
  // (the spans of one thread's mark count as one)
  enter(el) {
    clearTimeout(this.hideTimer);
    const same = this.el && this.el.dataset.thread === el.dataset.thread;
    this.el = el;
    if (same && (this.timer || !this.pop.hidden)) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = 0;
      let at = this.el;   // a redraw may have replaced the hovered element
      if (at && !at.isConnected) at = document.querySelector(`.pin[data-thread="${at.dataset.thread}"]:hover`);
      if (at && at.matches(':hover')) this.show(at);
    }, this.delay);
  }

  leave() { clearTimeout(this.timer); this.timer = 0; this.hideSoon(); }

  show(el) {
    clearTimeout(this.hideTimer);
    if (el.classList.contains('pin')) return this.place(el, el.dataset.label || 'Comment', 'pin:' + el.dataset.thread);
    const t = (this.app.S.threads || []).find((x) => x.id === el.dataset.thread);
    if (!t) return;
    if (this.pop.hidden || this.pop.dataset.thread !== t.id) {
      this.pop.dataset.thread = t.id;
      this.pop.replaceChildren(...[
        h('p', {}, h('b', {}, t.author + ': '), t.brief),
        t.n > 1 ? h('p', { class: 'muted small' }, `+${t.n - 1} more`) : null,
        h('p', { class: 'muted small' }, t.status === 'draft' ? 'Draft comment · click to finish it'
          : (t.status === 'resolved' ? 'Resolved · ' : '') + 'click to open the thread')].filter(Boolean));
      this.pop.hidden = false;
    }
    this.place(el);
  }

  // pin: a label to show; key: what it shows (unchanged: only moved)
  place(el, label, key) {
    if (label != null && (this.pop.hidden || this.pop.dataset.thread !== key)) {
      this.pop.dataset.thread = key;
      this.pop.replaceChildren(h('p', {}, label));
      this.pop.hidden = false;
    }
    const r = el.getBoundingClientRect(), w = this.pop.offsetWidth, ht = this.pop.offsetHeight;
    this.pop.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.pop.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  hideSoon() { clearTimeout(this.hideTimer); this.hideTimer = setTimeout(() => this.hide(), 250); }

  hide() { clearTimeout(this.timer); clearTimeout(this.hideTimer); this.timer = 0; this.el = null; this.pop.hidden = true; }
}
