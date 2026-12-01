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

  // Source position -> rects [{page, line, x, y, w, h}] in PDF points from the top-left.
  forward(name, line, maxGap = 40) {
    const rows = this.byFile.get(this.fileId.get(name));
    if (!rows || !rows.length) return [];
    let lo = 0, hi = rows.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (rows[mid][0] < line) lo = mid + 1; else hi = mid;
    }
    let i = lo, target;
    if (i < rows.length && rows[i][0] - line <= maxGap) {
      target = rows[i][0];
    } else if (i > 0) {
      target = rows[i - 1][0];
      while (i > 0 && rows[i - 1][0] === target) i--;
    } else {
      target = rows[i][0];
    }
    const u = this.unit, rects = [];
    for (; i < rows.length && rows[i][0] === target; i++) {
      const flat = this.pages[rows[i][1]], o = rows[i][2];
      rects.push({ page: rows[i][1] + 1, line: target, x: flat[o + 2] / u, y: flat[o + 4] / u,
                   w: (flat[o + 3] - flat[o + 2]) / u, h: (flat[o + 5] - flat[o + 4]) / u });
    }
    rects.sort((a, b) => a.page - b.page || a.y - b.y || a.x - b.x);
    const first = rects[0].page;
    return rects.filter((r) => r.page - first <= 1);
  }

  // PDF position (1-based page, points from the top-left) -> {file, line} or null.
  inverse(page, x, y) {
    if (page < 1 || page > this.pages.length) return null;
    const flat = this.pages[page - 1], px = x * this.unit, py = y * this.unit;
    let best = -1, bestD = Infinity, bestA = Infinity;
    for (let i = 0; i < flat.length; i += 6) {
      const x1 = flat[i + 2], x2 = flat[i + 3], y1 = flat[i + 4], y2 = flat[i + 5];
      const dx = px >= x1 && px <= x2 ? 0 : Math.min(Math.abs(px - x1), Math.abs(px - x2));
      const dy = py >= y1 && py <= y2 ? 0 : Math.min(Math.abs(py - y1), Math.abs(py - y2));
      const d = dx + 3 * dy, a = (x2 - x1) * (y2 - y1);
      if (d < bestD || (d === bestD && a < bestA)) { best = i; bestD = d; bestA = a; }
    }
    if (best < 0) return null;
    return { file: this.files[flat[best]], line: flat[best + 1] };
  }
}
