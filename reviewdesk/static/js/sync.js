// SyncTeX in the browser: the server's answers only (reviewdesk/synctex.py Index, served
// by server.py), no lookup of its own.
// - forward: the rects of every source line, as GET /api/p/P/synctex/lines sends them
//   (Index.lines: {file: {line: [[page, x, y, w, h]]}}, PDF points from the top-left,
//   sorted by page, y, x); a line typeset nothing: none.
// - inverse: a PDF point's source line is asked for (main.js inverse: synctex/inverse).
// `raw` (the bundle's index: {unit, files, pages}) stays here as `unit` and `pages` for
// the plan marks' page margin (statusmarks.js pageLeft).

export class SyncIndex {
  constructor(raw, lines) {
    this.unit = (raw && raw.unit) || 10;
    this.pages = (raw && raw.pages) || [];
    this.lines = (lines && lines.lines) || {};
  }

  has(name) { return Object.prototype.hasOwnProperty.call(this.lines, name); }

  // Source line -> the rects [{page, line, x, y, w, h}] of exactly that line (the server's
  // order); [] when the line typeset nothing or the file is not in the index.
  forward(name, line) {
    const rects = (this.has(name) && this.lines[name][line]) || [];
    return rects.map(([page, x, y, w, h]) => ({ page, line, x, y, w, h }));
  }
}

// The exact PDF places of the sources' \label commands (the bundle's labels.json, written
// by the build: reviewdesk/bundle.py label_marks_read). A \label typesets nothing, so a line
// that holds only labels has no SyncTeX box; its place is its first label's place.
// data = {labels: [{key, file, line, col, page, x, y} | {key, file, line, col, why}]}
export class LabelIndex {
  constructor(data, more) {
    this.byLine = new Map();
    this.entries = [...((more && more.entries) || []), ...((data && data.labels) || [])];
    for (const e of this.entries) {
      const k = `${e.file}:${e.line}`;
      if (!this.byLine.has(k)) this.byLine.set(k, []);
      this.byLine.get(k).push(e);
    }
    for (const list of this.byLine.values()) list.sort((a, b) => a.col - b.col);
  }

  // a new index of these and the data's labels: the labels come per plan node key / open file
  with(data) { return new LabelIndex(data, this); }

  // the label `key` on line `line` of `file`, or (no key) the line's first label; null when none
  at(file, line, key) {
    const list = this.byLine.get(`${file}:${line}`) || [];
    return (key ? list.find((e) => e.key === key) : list[0]) || null;
  }

  // a label's place as a rect of zero size (PDF points from the top-left), or null when it has none
  static rect(e) {
    return e && e.page ? { page: e.page, line: e.line, x: e.x, y: e.y, w: 0, h: 0, label: e.key } : null;
  }
}
