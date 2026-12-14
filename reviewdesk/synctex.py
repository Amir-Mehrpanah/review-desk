"""SyncTeX: parse a .synctex(.gz) file into a compact span index, and look it up.

The index is what the browser downloads; it is built once at publish time.

Index format (JSON):
    {
      "version": 1,
      "unit": 10,                 # coordinates are in 1/unit big points (PDF points)
      "files": ["chapters/a.tex", ...],          # project-relative, index = file id
      "pages": [[f, line, x1, x2, y1, y2, ...], ...]   # pages[0] is PDF page 1
    }
A span says: source line `line` of file `f` produced the rectangle x1..x2 by
y1..y2 on that page. The origin is the page's top-left corner, y grows downward.

Spans are derived from SyncTeX records like this: inside each hbox, the leaf
records (glue, kern, math, current-point, void boxes, rules) are grouped into
runs with the same file and line; each run becomes one span with the vertical
extent of its hbox. An hbox with no usable leaf becomes one span of its own.
"""
import gzip
import os

SP_PER_BP = 65781.76  # scaled points per PDF point (65536 * 72.27 / 72)
UNIT = 10             # index coordinates are tenths of a PDF point


def _open(path):
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def _nums(rest):
    """'267,71:6526379,3275503:21630286,623900,267389' -> (tag, line, [h, v, W, H, D])."""
    parts = rest.split(":")
    link = parts[0].split(",")
    tag, line = int(link[0]), int(link[1])
    vals = []
    for part in parts[1:]:
        for piece in part.split(","):
            vals.append(int(piece))
    return tag, line, vals


def parse(path, root=None):
    """Read a SyncTeX file and return the index dict described in the module doc.

    `root` is the directory the TeX run happened in; file names under it become
    project-relative, and records from files outside it (the TeX distribution)
    are dropped. Default: the directory of the first input file.
    """
    inputs = {}
    unit, mag, xoff, yoff = 1, 1000, 0, 0
    pages = {}
    with _open(path) as handle:
        cur = None            # span list of the sheet being read
        sheet_own = None      # (tag, line) of the sheet's outermost box: where TeX was at shipout
        stack = []            # open boxes: [kind, tag, line, h, v, W, H, D, leaves, had_child_span]
        for raw in handle:
            line = raw.rstrip("\n")
            if not line:
                continue
            c = line[0]
            if c in "xgk$hr" and cur is not None and len(line) > 1 and (line[1].isdigit()):
                try:
                    tag, ln, vals = _nums(line[1:])
                except (ValueError, IndexError):
                    continue
                if stack and stack[-1][0] == "(":
                    width = vals[2] if c in "khr" and len(vals) > 2 else 0
                    stack[-1][8].append((tag, ln, vals[0], vals[0] + max(width, 0)))
            elif c in "([" and cur is not None:
                try:
                    tag, ln, vals = _nums(line[1:])
                except (ValueError, IndexError):
                    continue
                vals = (vals + [0, 0, 0, 0, 0])[:5]
                if sheet_own is None:
                    sheet_own = (tag, ln)
                stack.append([c, tag, ln] + vals + [[], False])
            elif c in ")]" and cur is not None:
                if not stack:
                    continue
                box = stack.pop()
                if box[0] != "(":
                    continue
                made = _close_hbox(box, cur, sheet_own)
                if (made or box[9]) and stack:
                    for outer in stack:
                        outer[9] = True
            elif c == "{":
                try:
                    cur = pages.setdefault(int(line[1:]), [])
                except ValueError:
                    cur = None
                stack = []
                sheet_own = None
            elif c == "}":
                cur = None
                stack = []
            elif line.startswith("Input:"):
                _, tag, name = line.split(":", 2)
                inputs[int(tag)] = name
            elif cur is None:
                if line.startswith("Unit:"):
                    unit = int(line[5:])
                elif line.startswith("Magnification:"):
                    mag = int(line[14:])
                elif line.startswith("X Offset:"):
                    xoff = int(line[9:])
                elif line.startswith("Y Offset:"):
                    yoff = int(line[9:])

    if root is None and inputs:
        root = os.path.dirname(os.path.normpath(inputs[min(inputs)]))
    root = os.path.normpath(root) if root else None

    rel = {}
    for tag, name in inputs.items():
        norm = os.path.normpath(name)
        if root and (norm == root or norm.startswith(root + os.sep)):
            rel[tag] = os.path.relpath(norm, root).replace(os.sep, "/")
        elif not os.path.isabs(norm):
            rel[tag] = norm.replace(os.sep, "/")

    files, file_id = [], {}
    scale = unit * mag / 1000.0 / SP_PER_BP * UNIT
    out_pages = []
    for number in range(1, (max(pages) if pages else 0) + 1):
        flat = []
        seen = set()
        for tag, ln, x1, x2, y1, y2 in pages.get(number, ()):
            name = rel.get(tag)
            if name is None or ln <= 0:
                continue
            if name not in file_id:
                file_id[name] = len(files)
                files.append(name)
            rec = (file_id[name], ln,
                   round((x1 + xoff) * scale), round((x2 + xoff) * scale),
                   round((y1 + yoff) * scale), round((y2 + yoff) * scale))
            if rec[3] - rec[2] < 1 or rec[5] - rec[4] < 1 or rec in seen:
                continue
            seen.add(rec)
            flat.extend(rec)
        out_pages.append(flat)
    return {"version": 1, "unit": UNIT, "files": files, "pages": out_pages}


def _close_hbox(box, out, sheet_own=None):
    """Turn one closed hbox into spans (in sp); returns True if it made any."""
    _, tag, ln, h, v, w, height, depth, leaves, had_child = box
    if height + depth <= 0:
        return False
    y1, y2 = v - height, v + depth
    left, right = h, h + max(w, 0)
    if not leaves:
        if had_child or w <= 0:
            return False
        out.append((tag, ln, left, right, y1, y2))
        return True
    runs = []
    for ltag, lln, x1, x2 in leaves:
        if runs and runs[-1][0] == ltag and runs[-1][1] == lln:
            runs[-1][2] = min(runs[-1][2], x1)
            runs[-1][3] = max(runs[-1][3], x2)
        else:
            runs.append([ltag, lln, x1, x2])
    # TeX tags some material not with the line it came from but with the line
    # where the paragraph ended (the hbox's own line: the indent box and left
    # skip at the start of every output line) or where the page was shipped out
    # (the sheet's outermost box; LuaTeX does this to inline math and
    # citations). Such a run is not text of that source line, so it is folded
    # into its neighbour. A last run is kept when it continues the previous
    # source line, since then it probably is real text.
    late = ((tag, ln), sheet_own)
    if any((r[0], r[1]) not in late for r in runs):
        kept, carry = [], None
        for i, run in enumerate(runs):
            if (run[0], run[1]) in late:
                last = i == len(runs) - 1
                if last and kept and kept[-1][0] == run[0] and kept[-1][1] == run[1] - 1:
                    kept.append(run)
                elif kept:
                    kept[-1][3] = max(kept[-1][3], run[3])
                else:
                    carry = run if carry is None else [run[0], run[1], min(carry[2], run[2]), max(carry[3], run[3])]
                continue
            if carry is not None:
                run[2] = min(run[2], carry[2])
                run[3] = max(run[3], carry[3])
                carry = None
            if kept and kept[-1][0] == run[0] and kept[-1][1] == run[1]:
                kept[-1][3] = max(kept[-1][3], run[3])
            else:
                kept.append(run)
        runs = kept
    if not had_child:
        runs[0][2] = min(runs[0][2], left)
        if right > left:
            runs[-1][3] = max(runs[-1][3], right)
    for i, run in enumerate(runs):
        end = run[3]
        if i + 1 < len(runs) and runs[i + 1][2] > end:
            end = runs[i + 1][2]
        out.append((run[0], run[1], run[2], end, y1, y2))
    return True


class Index:
    """Lookup over an index dict. The page asks the server (server.py: synctex/lines,
    synctex/inverse); it has no lookup of its own."""

    def __init__(self, data):
        self.unit = data.get("unit", UNIT)
        self.files = data["files"]
        self.pages = data["pages"]
        self._lines = None

    def lines(self):
        """Every source line with typeset boxes -> its rects (forward):
        {file: {line: [[page (1-based), x, y, w, h], ...]}}, sorted by page, y, x
        (spans in index order on ties), in PDF points from the page's top-left."""
        if self._lines is None:
            out, u = {}, float(self.unit)
            for p, flat in enumerate(self.pages):
                for i in range(0, len(flat), 6):
                    f, line, x1, x2, y1, y2 = flat[i:i + 6]
                    out.setdefault(self.files[f], {}).setdefault(line, []).append(
                        [p + 1, x1 / u, y1 / u, (x2 - x1) / u, (y2 - y1) / u])
            for by_line in out.values():
                for rects in by_line.values():
                    rects.sort(key=lambda r: (r[0], r[2], r[1]))
            self._lines = out
        return self._lines

    def subset(self, file=None, pages=None):
        """The forward map of one file (`file`) or of the given 1-based pages, as lines(),
        with each page's leftmost text x in PDF points: {"lines": {...}, "left": {page: x}}.
        What the page needs: the places of the plan marks and comments it draws now."""
        out, left, u = {}, {}, float(self.unit)
        wanted = [p for p in (pages or []) if 1 <= p <= len(self.pages)]
        for n in wanted:
            flat = self.pages[n - 1]
            xs = [flat[i + 2] for i in range(0, len(flat), 6) if flat[i + 2] > 0]
            left[str(n)] = min(xs) / u if xs else 72
        if file is not None:
            if file in self.lines():
                out[file] = self.lines()[file]
        else:
            for name, by_line in self.lines().items():
                for line, rects in by_line.items():
                    keep = [r for r in rects if r[0] in wanted]
                    if keep:
                        out.setdefault(name, {})[line] = keep
        return {"lines": out, "left": left}

    def forward(self, name, line):
        """Source line -> the rects of exactly that line, sorted by page, y, x.

        Each rect: {"page": 1-based, "line", "x", "y", "w", "h"} in PDF points from
        the page's top-left. [] when the line typeset nothing (a comment, a blank
        line, a lone \\label) or the file is not in the index; no other line stands in.
        """
        return [{"page": r[0], "line": line, "x": r[1], "y": r[2], "w": r[3], "h": r[4]}
                for r in self.lines().get(name, {}).get(line, [])]

    def inverse(self, page, x, y):
        """PDF position (1-based page, points from top-left) -> {"file", "line"} of the
        span that holds the point (x1 <= x < x2, y1 <= y < y2), or None when no span
        holds it. Spans nest (an inner hbox inside its line's run): the smallest
        holding span, the innermost, wins.
        """
        if page < 1 or page > len(self.pages):
            return None
        flat = self.pages[page - 1]
        px, py = x * self.unit, y * self.unit
        best, best_area = None, None
        for i in range(0, len(flat), 6):
            x1, x2, y1, y2 = flat[i + 2], flat[i + 3], flat[i + 4], flat[i + 5]
            if not (x1 <= px < x2 and y1 <= py < y2):
                continue
            area = (x2 - x1) * (y2 - y1)
            if best_area is None or area < best_area:
                best, best_area = i, area
        if best is None:
            return None
        return {"file": self.files[flat[best]], "line": flat[best + 1]}
