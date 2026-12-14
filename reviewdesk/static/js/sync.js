// SyncTeX in the browser: the server's answers only (reviewdesk/synctex.py Index, served
// by server.py), no lookup of its own.
// - forward: the rects of every source line, as GET /api/p/P/synctex/lines sends them
//   (Index.lines: {file: {line: [[page, x, y, w, h]]}}, PDF points from the top-left,
//   sorted by page, y, x); a line typeset nothing: none.
// - inverse: a PDF point's source line is asked for (main.js inverse: synctex/inverse).

export class SyncIndex {
  // `url`: the bundle's synctex/lines endpoint. Nothing is loaded with the page: the places
  // come per open file (ensureFile) and per rendered page (ensurePages, with its left margin
  // for the plan marks), the file names that typeset anything once (names); `onload` runs
  // when something arrived, so the marks draw again.
  constructor(url, get, onload) {
    this.url = url; this.get = get; this.onload = onload || (() => {});
    this.files = {};          // file -> {line: rects}, the whole file
    this.pageLines = {};      // file -> {line: {page: rects}}, of the pages loaded
    this.left = {};           // page -> leftmost text x (PDF points)
    this.pagesDone = new Set();
    this.asked = new Map();
    this.names = null;        // Set of files with typeset lines, once known
    this.rev = 0;
  }

  once(key, query, take) {
    if (!this.asked.has(key)) {
      this.asked.set(key, this.get(`${this.url}?${query}`).then((d) => { take(d); this.rev++; this.onload(); })
        .catch(() => this.asked.delete(key)));
    }
    return this.asked.get(key);
  }

  loadNames() { return this.once('names', 'names=1', (d) => { this.names = new Set(d.files); }); }

  ensureFile(name) {
    return this.once('f:' + name, 'file=' + encodeURIComponent(name), (d) => { Object.assign(this.files, d.lines); });
  }

  ensurePages(pages) {
    const todo = pages.filter((n) => !this.pagesDone.has(n));
    if (!todo.length) return Promise.resolve();
    todo.forEach((n) => this.pagesDone.add(n));
    return this.once('p:' + todo.join(), 'pages=' + todo.join(','), (d) => {
      Object.assign(this.left, d.left);
      for (const [f, by] of Object.entries(d.lines)) {
        for (const [line, rects] of Object.entries(by)) {
          const mine = ((this.pageLines[f] || (this.pageLines[f] = {}))[line] || (this.pageLines[f][line] = {}));
          for (const r of rects) (mine[r[0]] || (mine[r[0]] = [])).push(r);   // by page: the server's order within it
        }
      }
    });
  }

  // a rendered page wants its places: the pages rendered together go in one request
  want(n) {
    (this.queue || (this.queue = new Set())).add(n);
    if (!this.timer) this.timer = setTimeout(() => { const q = [...this.queue]; this.queue = null; this.timer = 0; this.ensurePages(q); }, 20);
  }

  // does the build hold anything of this file (true until the names are known)
  has(name) { return this.names ? this.names.has(name) : true; }

  pageLeft(n) { return this.left[n] === undefined ? 72 : this.left[n]; }

  // Source line -> the rects [{page, line, x, y, w, h}] of exactly that line (the server's
  // order); [] when the line typeset nothing, the file is not in the index, or its place is
  // not loaded yet (the marks draw again when it is).
  forward(name, line) {
    let rects = (this.files[name] || {})[line];
    if (!rects) {   // the pages loaded: in page order
      const by = (this.pageLines[name] || {})[line] || {};
      rects = Object.keys(by).map(Number).reduce((all, n) => all.concat(by[n]), []);
    }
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
