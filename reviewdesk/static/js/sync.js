// SyncTeX index lookup in the browser. Same logic as reviewdesk/synctex.py (class Index);
// tests/test_synctex.py runs both on the same fixture and compares the answers.
//
// index = {unit, files: [name...], pages: [[f, line, x1, x2, y1, y2, ...], ...]}

export class SyncIndex {
  constructor(data) {
    this.unit = data.unit || 10;
    this.files = data.files || [];
    this.pages = data.pages || [];
    this.fileId = new Map(this.files.map((name, i) => [name, i]));
    this.byFile = new Map();
    this.pages.forEach((flat, p) => {
      for (let i = 0; i < flat.length; i += 6) {
        let rows = this.byFile.get(flat[i]);
        if (!rows) this.byFile.set(flat[i], (rows = []));
        rows.push([flat[i + 1], p, i]);
      }
    });
    for (const rows of this.byFile.values()) {
      rows.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
    }
  }

  has(name) { return this.byFile.has(this.fileId.get(name)); }

  // Source line -> the rects [{page, line, x, y, w, h}] (PDF points from the top-left) of
  // exactly that line, sorted by page, y, x; [] when the line typeset nothing (a comment,
  // a blank line, a lone \label) or the file is not in the index. No other line stands in.
  forward(name, line) {
    const rows = this.byFile.get(this.fileId.get(name));
    if (!rows || !rows.length) return [];
    let i = 0, hi = rows.length;
    while (i < hi) {
      const mid = (i + hi) >> 1;
      if (rows[mid][0] < line) i = mid + 1; else hi = mid;
    }
    const u = this.unit, rects = [];
    for (; i < rows.length && rows[i][0] === line; i++) {
      const flat = this.pages[rows[i][1]], o = rows[i][2];
      rects.push({ page: rows[i][1] + 1, line, x: flat[o + 2] / u, y: flat[o + 4] / u,
                   w: (flat[o + 3] - flat[o + 2]) / u, h: (flat[o + 5] - flat[o + 4]) / u });
    }
    return rects.sort((a, b) => a.page - b.page || a.y - b.y || a.x - b.x);
  }

  // PDF position (1-based page, points from the top-left) -> {file, line} of the box that
  // holds the point (x1 <= x < x2, y1 <= y < y2), or null when no box holds it. Boxes nest
  // (an inner hbox inside its line's run): the innermost, the smallest holding box, wins.
  inverse(page, x, y) {
    if (page < 1 || page > this.pages.length) return null;
    const flat = this.pages[page - 1], px = x * this.unit, py = y * this.unit;
    let best = -1, bestA = Infinity;
    for (let i = 0; i < flat.length; i += 6) {
      const x1 = flat[i + 2], x2 = flat[i + 3], y1 = flat[i + 4], y2 = flat[i + 5];
      if (px < x1 || px >= x2 || py < y1 || py >= y2) continue;
      const a = (x2 - x1) * (y2 - y1);
      if (a < bestA) { best = i; bestA = a; }
    }
    if (best < 0) return null;
    return { file: this.files[flat[best]], line: flat[best + 1] };
  }
}

// The exact PDF places of the sources' \label commands (the bundle's labels.json, written
// by the build: reviewdesk/bundle.py label_marks_read). A \label typesets nothing, so a line
// that holds only labels has no SyncTeX box; its place is its first label's place.
// data = {labels: [{key, file, line, col, page, x, y} | {key, file, line, col, why}]}
export class LabelIndex {
  constructor(data) {
    this.byLine = new Map();
    for (const e of (data && data.labels) || []) {
      const k = `${e.file}:${e.line}`;
      if (!this.byLine.has(k)) this.byLine.set(k, []);
      this.byLine.get(k).push(e);
    }
    for (const list of this.byLine.values()) list.sort((a, b) => a.col - b.col);
  }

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
