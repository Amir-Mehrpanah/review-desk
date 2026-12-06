// The diff underline, like a word processor's track changes: the words added since the
// base get a thin green underline, the words removed are shown in red, struck through,
// at the place they were removed. Both panes, from each hunk's `changes` and `word_marks`
// (the server: reviewdesk/diff.py changes, reviewdesk/diffmarks.py places).
// - Editor: the added ranges marked in the text (CodeMirror markText); each removed text a
//   non-editable widget at its place (a bookmark), so the file's text is unchanged. A
//   click on a removed text opens the hunk's change view (as its gutter mark does).
// - PDF: an underline under each added word, from the word's typeset start to its end,
//   and each removed text in red, struck through, above the line at the place it stood
//   (only where the build's word marks place it exactly: diffmarks.py). A click opens the
//   hunk's change view (as its change bar does).
import { h } from './dom.js';

export class EditorWords {
  // open(hunk): show the hunk's change view
  constructor(cm, open) {
    this.cm = cm;
    this.open = open;
    this.marks = [];
  }

  clear() {
    for (const m of this.marks) m.clear();
    this.marks = [];
  }

  // hunks: the open file's (lines of the saved file); shown: whether to draw them
  set(hunks, shown) {
    this.clear();
    if (!shown) return;
    const cm = this.cm, last = cm.lineCount();
    const at = (line, ch) => (line >= 1 && line <= last && ch <= cm.getLine(line - 1).length ? { line: line - 1, ch } : null);
    for (const hunk of hunks) {
      const changes = hunk.changes || { added: [], removed: [] };
      for (const [line, a, b] of changes.added) {
        const from = at(line, a), to = at(line, b);
        if (from && to) this.marks.push(cm.markText(from, to, { className: 'rd-diff-uline' }));
      }
      for (const [line, ch, text] of changes.removed) {
        const place = at(line, ch);
        if (!place) continue;
        const el = h('span', { class: 'rd-diff-strike', role: 'button', tabindex: '-1', 'aria-label': `Removed: ${text}`,
                               title: `Removed against ${hunk.base || 'the base'}: click to show the change` }, text);
        el.addEventListener('mousedown', (ev) => { ev.preventDefault(); ev.stopPropagation(); });
        el.addEventListener('click', (ev) => { ev.preventDefault(); ev.stopPropagation(); this.open(hunk); });
        this.marks.push(cm.setBookmark(place, { widget: el, insertLeft: true }));
      }
    }
  }
}

const UNDER = 1.5;   // points from the baseline down to the underline

export class PdfWords {
  // open(item, el): show item's change view ({hunk, base, path, actions, page}) beside el
  constructor(pdf, open) {
    this.pdf = pdf;
    this.open = open;
    this.marks = [];   // [{m (a word mark), item (its change view's, the same object across redraws)}]
    this.shown = false;
    pdf.bus.on('pagerendered', () => this.draw());
    pdf.bus.on('scalechanging', () => setTimeout(() => this.draw(), 0));
  }

  // items: [{hunk, base, path, actions}] of every file shown
  set(items, shown) {
    this.marks = items.flatMap((item) => (item.hunk.word_marks || []).map((m) => ({ m, item: { ...item, page: m.page } })));
    this.shown = shown;
    this.draw();
  }

  draw() {
    for (const old of this.pdf.el.querySelectorAll('.diff-uline, .diff-strike')) old.remove();
    if (!this.shown) return;
    const scale = this.pdf.scale;
    for (const { m, item } of this.marks) {
      const page = this.pdf.pageEl(m.page), box = this.pdf.pageBox(m.page);
      if (!page || !box) continue;
      let el;
      if (m.kind === 'added') {
        el = h('button', { type: 'button', class: 'diff-uline', 'aria-label': `Added in ${item.path}: show the change`,
                           title: `Added against ${item.base}: click to show the change` });
        el.style.left = ((m.x0 - box[0]) * scale) + 'px';
        el.style.width = ((m.x1 - m.x0) * scale) + 'px';
        el.style.top = ((box[3] - m.y) * scale) + 'px';
        el.style.height = (UNDER * scale) + 'px';
      } else {
        el = h('button', { type: 'button', class: 'diff-strike', 'aria-label': `Removed in ${item.path}: ${m.text}`,
                           title: `Removed against ${item.base}: ${m.text}` }, m.text);
        el.style.left = ((m.x - box[0]) * scale) + 'px';
        el.style.top = ((box[3] - m.y - m.up) * scale) + 'px';   // its bottom on the line's top
        el.style.fontSize = (m.up * 0.8 * scale) + 'px';
      }
      el.addEventListener('click', (ev) => { ev.stopPropagation(); this.open(item, el, ev.detail === 0); });
      el.addEventListener('dblclick', (ev) => ev.stopPropagation());
      page.appendChild(el);
    }
  }
}
