"""Changed lines of a file against an older version, as hunks for the diff gutter
(like VS Code's), the change view's Commit and Discard and `review-desk queue
commit`: the hunks of git's own diff (`git diff --no-index -U0` of the two texts
in temporary files; Python difflib only when git cannot be run), each split into
one piece per unit of text, so that a hunk never holds two paragraphs.

A hunk is
    {"kind": "modified" | "added" | "deleted",
     "start": first line of the hunk in the new text (1-based),
     "count": how many new lines it covers (0 for a deletion),
     "old_start": first line in the old text, "old": [old lines], "new": [new lines]}

A deletion has no new lines; its `start` is the line the removed lines stood
before (one past the last line when they were at the end). An insertion has no
old lines; its `old_start` is the old line it goes before.

A modified hunk also has "old_spans" and "new_spans": per old / new line, the
[start, end) character ranges that changed within it (word level, like VS Code's
stronger highlight), in UTF-16 code units so the browser can slice its strings,
and "removed": [[line, ch, text]] the old text each change took out (whitespace
runs made one space; none when only whitespace went), at the place in the new
text where it stood (line 1-based, ch in UTF-16 units: where the new text of the
same change begins). `changes` gives any hunk's added ranges and removed texts
in one form, for the diff underline (like a word processor's track changes).

Units (`Units`). Each text, old and new, is cut into units by its own lines,
classified by planmarks.line_kind: a unit is a paragraph with its head and its
tail: a new unit begins at the first line, at a non-blank line after a blank
line, and at a heading or plan-marker line (`% plan: <node-id>`) once the unit
has a text line (kind prose). So a unit is the heading, label, marker and
comment lines above a paragraph, its lines, and the blank lines after it; a
plan node's place (its marker's paragraph) is in one unit, and two places
never share one. A unit's names: its heading lines (labels and comments
taken out), its marker ids, its labels.

Splitting (`split`). A git hunk's old lines are cut where an old unit begins,
its new lines where a new unit begins: its old parts and new parts (a part of
blank lines only, no one's text, joins the part after it, or the one before
it when it is last). One part
on each side (or none): the hunk stays whole. Otherwise the parts are paired,
in order (no pair crosses another), one old part with at most one new part:
two parts may pair unless they have different headings or different marker
ids and no name in common; the pairing chosen has the most pairs that share a
name, then the most pairs, then the most shared words (\\w+, counted with
repeats), and on a tie the earliest pair and a deletion before an insertion.
A pair is a piece: the old part's lines replaced by the new part's (none when
they are equal). An old part paired with nothing is a deletion piece, a new
part paired with nothing an insertion piece; in each run between two pairs the
insertions come first, at the old line after the last pair, and the deletions
after them. So a new paragraph (a heading or node the old text does not have)
next to a deleted one is an insertion of its own, and a paragraph rewritten in
place is one modified piece. Every count is exact: no similarity threshold.

The pieces of one git hunk touch each other, so a piece is checked against the
file by being one of its hunks now (`current`), not by the lines around it;
then each applies alone (`apply_hunks`: Commit of HEAD, Discard with
`reverse`) and leaves the others applicable. `scoped` gives the hunks on the
units holding given lines, for `queue commit`.
"""
import difflib
import os
import re
import subprocess
import tempfile
from collections import Counter

from . import headings, journal, planmarks

KINDS = {"replace": "modified", "insert": "added", "delete": "deleted"}
HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
TOKEN = re.compile(r"\w+|\n|[^\S\n]+|[^\w\s]")   # words, a newline, other whitespace, one punctuation mark
MAX_TOKENS = 4000                                   # bigger hunks get no word spans (SequenceMatcher is quadratic)


def lines(text):
    """Text -> its lines; a final newline does not make an extra empty line."""
    if not text:
        return []
    out = text.split("\n")
    if out[-1] == "":
        out.pop()
    return out


def _hunk(old, new, i1, i2, j1, j2):
    kind = "modified" if i2 > i1 and j2 > j1 else "added" if j2 > j1 else "deleted"
    hunk = {"kind": kind, "start": j1 + 1, "count": j2 - j1, "old_start": i1 + 1,
            "old": old[i1:i2], "new": new[j1:j2]}
    if kind == "modified":
        hunk["old_spans"], hunk["new_spans"], removed = _word_diff(hunk["old"], hunk["new"])
        hunk["removed"] = [[j1 + 1 + line, ch, text] for line, ch, text in removed]
    return hunk


def _git_ranges(old, new):
    """[(i1, i2, j1, j2)] of the changed line ranges (0-based, end exclusive) from
    git's diff of the two line lists, or None when git cannot give them."""
    with tempfile.TemporaryDirectory(prefix="rd-diff-") as tmp:
        paths = []
        for name, body in (("old", old), ("new", new)):
            path = os.path.join(tmp, name)
            with open(path, "wb") as handle:
                handle.write("".join(x + "\n" for x in body).encode("utf-8", errors="surrogatepass"))
            paths.append(path)
        try:
            proc = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--no-index", "-U0", "--no-color",
                                   "--no-ext-diff", "--no-textconv", "--text", "--"] + paths,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=tmp,
                                  env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1"), timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
    if proc.returncode not in (0, 1):
        return None
    out = []
    for m in HEADER.finditer(proc.stdout.decode("utf-8", errors="replace")):
        a, b = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))
        c, d = int(m.group(3)), 1 if m.group(4) is None else int(m.group(4))
        i1 = a if b == 0 else a - 1          # a count of 0: git names the line before the gap
        j1 = c if d == 0 else c - 1
        out.append((i1, i1 + b, j1, j1 + d))
    if proc.returncode == 1 and not out:
        return None
    return out


def _difflib_ranges(old, new):
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def hunks(old_text, new_text):
    """`old_text` None: the file is new, every line is added. Git's hunks, each
    split into its units' pieces (`split`)."""
    old, new = lines(old_text), lines(new_text)
    if old == new:
        return []
    ranges = _git_ranges(old, new)
    if ranges is None:
        ranges = _difflib_ranges(old, new)
    old_units, new_units = Units(old), Units(new)
    return [piece for r in ranges for piece in split(old, new, r, old_units, new_units)]


# --- units -------------------------------------------------------------------

HEADS = ("heading", "marker")                 # line kinds that open a unit after text
LABEL = re.compile(r"\\label\{([^{}]*)\}")
WORD = re.compile(r"\w+")


class Units:
    """The units of a text's lines (see the module docstring): `of[k]` the unit of
    line k (0-based), `names[u]` its names {"heading", "marker", "label"} (sets)."""

    def __init__(self, text_lines):
        self.of, self.names = [], []
        unit, prose, prev = -1, False, "blank"
        for k, line in enumerate(text_lines):
            line = line[:-1] if line.endswith("\r") else line
            kind = planmarks.line_kind(line)
            if k == 0 or (kind != "blank" and prev == "blank") or (kind in HEADS and prose):
                unit, prose = unit + 1, False
                self.names.append({"heading": set(), "marker": set(), "label": set()})
            names = self.names[unit]
            if kind == "prose":
                prose = True
            elif kind == "marker":
                names["marker"].add(planmarks.marker_id(line))
            elif kind in ("heading", "label"):
                clean = headings.strip_comments(line).strip()
                names["label"].update(LABEL.findall(clean))
                if kind == "heading":
                    names["heading"].add(LABEL.sub("", clean).strip())
            self.of.append(unit)
            prev = kind

    def parts(self, i1, i2, body):
        """Lines i1..i2-1 of `body` cut where a unit begins -> [(unit, start, end)];
        a part of blank lines only goes with the part after it (else before it)."""
        cut = []
        for k in range(i1, i2):
            if cut and cut[-1][0] == self.of[k]:
                cut[-1] = (cut[-1][0], cut[-1][1], k + 1)
            else:
                cut.append((self.of[k], k, k + 1))
        out = []
        for part in cut:
            if out and not any(x.strip() for x in body[out[-1][1]:out[-1][2]]):
                part = (part[0], out.pop()[1], part[2])
            out.append(part)
        if len(out) > 1 and not any(x.strip() for x in body[out[-1][1]:out[-1][2]]):
            last = out.pop()
            out[-1] = (out[-1][0], out[-1][1], last[2])
        return out

    def span(self, k):
        """(first, last) line (0-based) of the unit of line k."""
        u = self.of[k]
        first, last = k, k
        while first > 0 and self.of[first - 1] == u:
            first -= 1
        while last + 1 < len(self.of) and self.of[last + 1] == u:
            last += 1
        return first, last


def _score(a, b, words_a, words_b):
    """The worth of pairing two parts (names a, b of their units, Counters of their
    words): (1 for a shared name, 1, shared words); None when they may not pair."""
    if any(a[k] & b[k] for k in a):
        same = 1
    elif any(a[k] and b[k] for k in ("heading", "marker")):
        return None
    else:
        same = 0
    return (same, 1, sum((words_a & words_b).values()))


def _pairing(old_parts, new_parts, old_names, new_names, old_lines, new_lines):
    """The parts of one git hunk -> the ops [("pair", i, j) | ("del", i) | ("ins", j)]
    in text order: the monotone pairing of the most shared names, then the most
    pairs, then the most shared words (ties: the earliest pair, a deletion before
    an insertion); then in each run between two pairs the insertions first."""
    def words(body, part):
        return Counter(w for line in body[part[1]:part[2]] for w in WORD.findall(line))
    m, n = len(old_parts), len(new_parts)
    wo, wn = [words(old_lines, p) for p in old_parts], [words(new_lines, p) for p in new_parts]
    score = [[_score(old_names[p[0]], new_names[q[0]], wo[i], wn[j]) for j, q in enumerate(new_parts)]
             for i, p in enumerate(old_parts)]
    zero = (0, 0, 0)
    best = [[zero] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            top = max(best[i + 1][j], best[i][j + 1])
            if score[i][j] is not None:
                top = max(top, tuple(x + y for x, y in zip(score[i][j], best[i + 1][j + 1])))
            best[i][j] = top
    ops, run, i, j = [], [], 0, 0
    while i < m or j < n:
        s = score[i][j] if i < m and j < n else None
        if s is not None and tuple(x + y for x, y in zip(s, best[i + 1][j + 1])) == best[i][j]:
            ops += sorted(run, key=lambda op: op[0] != "ins") + [("pair", i, j)]
            run, i, j = [], i + 1, j + 1
        elif i < m and (j == n or best[i + 1][j] == best[i][j]):
            run.append(("del", i))
            i += 1
        else:
            run.append(("ins", j))
            j += 1
    return ops + sorted(run, key=lambda op: op[0] != "ins")


def split(old, new, rng, old_units, new_units):
    """One git hunk (rng: its line ranges i1, i2, j1, j2) -> its pieces, one per
    unit (see the module docstring)."""
    i1, i2, j1, j2 = rng
    old_parts, new_parts = old_units.parts(i1, i2, old), new_units.parts(j1, j2, new)
    out, at_old, at_new = [], i1, j1
    for op in _pairing(old_parts, new_parts, old_units.names, new_units.names, old, new):
        if op[0] == "pair":
            (_, a1, a2), (_, b1, b2) = old_parts[op[1]], new_parts[op[2]]
        elif op[0] == "del":
            (_, a1, a2), b1, b2 = old_parts[op[1]], at_new, at_new
        else:
            a1, a2, (_, b1, b2) = at_old, at_old, new_parts[op[1]]
        at_old, at_new = a2, b2
        if old[a1:a2] != new[b1:b2]:
            out.append(_hunk(old, new, a1, a2, b1, b2))
    return out


def inside(hunk, first, last):
    """Whether a hunk lies within new lines first..last: all its new lines are
    there, or, a deletion, it stands between two of them."""
    if hunk["count"]:
        return first <= hunk["start"] and hunk["start"] + hunk["count"] - 1 <= last
    return first < hunk["start"] <= last


class Straddle(ValueError):
    """A hunk reaches beyond the lines to commit (`hunk`: which)."""

    def __init__(self, message, hunk):
        ValueError.__init__(self, message)
        self.hunk = hunk


def scoped(old_text, new_text, first, last):
    """queue commit: the hunks of `new_text` against `old_text` on the units that
    hold new lines first..last. -> (hunks, (lo, hi)): those hunks, and the lines
    of those units. A hunk is on them when its new lines but blank ones are all
    on lo..hi (a blank line may go with the next unit's piece, `Units.parts`);
    with none, when it lies within lo..hi (`inside`). A hunk with such lines
    both on and off lo..hi: Straddle (by the units' rule no hunk has, so it
    names a defect)."""
    body = lines(new_text)
    if not body:
        return [], (first, last)
    units = Units(body)
    lo = units.span(min(max(first, 1), len(body)) - 1)[0] + 1
    hi = units.span(min(max(last, first, 1), len(body)) - 1)[1] + 1
    out = []
    for hunk in hunks(old_text, new_text):
        text = [hunk["start"] + k for k, line in enumerate(hunk["new"]) if line.strip()]   # its lines but blank ones
        on = [n for n in text if lo <= n <= hi]
        if on == text if text else inside(hunk, lo, hi):
            out.append(hunk)
        elif on:
            raise Straddle("the change on lines {}-{} reaches beyond lines {}-{}".format(
                hunk["start"], hunk["start"] + hunk["count"] - 1, lo, hi), hunk)
    return out, (lo, hi)


def _utf16(text, index):
    """A character index of `text` -> the same place in UTF-16 code units."""
    return index + sum(1 for ch in text[:index] if ord(ch) > 0xFFFF)


def _per_line(tokens, changed, count):
    """Changed token indices -> per line, merged [start, end) character ranges."""
    out = [[] for _ in range(count)]
    texts = [""] * count
    line, col = 0, 0
    for k, tok in enumerate(tokens):
        if tok == "\n":
            line, col = line + 1, 0
            continue
        if k in changed:
            ranges = out[line]
            if ranges and (ranges[-1][1] == col or texts[line][ranges[-1][1]:col].isspace()):
                ranges[-1][1] = col + len(tok)          # join spans parted only by whitespace
            else:
                ranges.append([col, col + len(tok)])
        texts[line] += tok
        col += len(tok)
    return [[[_utf16(texts[i], a), _utf16(texts[i], b)] for a, b in r] for i, r in enumerate(out)]


def _word_diff(old, new):
    """A token diff (words, punctuation, whitespace) of a modified hunk's joined lines ->
    (old spans, new spans, removed): the changed character ranges per old and new line
    (UTF-16), and [[new line index, ch (UTF-16), text]] of each change's old text that is
    not only whitespace, at the new text's place where the change begins."""
    a, b = TOKEN.findall("\n".join(old)), TOKEN.findall("\n".join(new))
    if len(a) + len(b) > MAX_TOKENS:
        return [[] for _ in old], [[] for _ in new], []
    at, line, col = [], 0, 0          # each token's (line, column) in the new lines, and the end's
    for tok in b:
        at.append((line, col))
        line, col = (line + 1, 0) if tok == "\n" else (line, col + len(tok))
    at.append((line, col))
    gone, came, removed = set(), set(), []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            gone.update(range(i1, i2))
            came.update(range(j1, j2))
            text = " ".join("".join(a[i1:i2]).split())
            if text:
                line, col = at[j1]
                removed.append([line, _utf16(new[line], col), text])
    return _per_line(a, gone, len(old)), _per_line(b, came, len(new)), removed


def spans(old, new):
    """The changed character ranges within the old and new lines of a modified hunk:
    a token diff (words, punctuation, whitespace) of the joined lines."""
    return _word_diff(old, new)[:2]


def changes(hunk, text_lines):
    """A hunk's words for the diff underline: {"added": [[line, start, end]], "removed":
    [[line, ch, text]]} (lines 1-based in the new text, UTF-16 units). Added: a modified
    hunk's new spans, an added hunk's lines (each from its first to its last non-blank
    character). Removed: a modified hunk's "removed"; a deleted hunk's old lines as one
    text, at the end of the line above them (the start of the file when they were first).
    `text_lines`: the new text's lines."""
    if hunk["kind"] == "modified":
        added = [[hunk["start"] + i, a, b] for i, ranges in enumerate(hunk.get("new_spans") or []) for a, b in ranges]
        return {"added": added, "removed": [list(r) for r in hunk.get("removed") or []]}
    if hunk["kind"] == "added":
        added = []
        for i, line in enumerate(hunk["new"]):
            body = line.strip()
            if body:
                a = len(line) - len(line.lstrip())
                added.append([hunk["start"] + i, _utf16(line, a), _utf16(line, a + len(body))])
        return {"added": added, "removed": []}
    text = " ".join(" ".join(hunk["old"]).split())
    if not text:
        return {"added": [], "removed": []}
    above = min(hunk["start"] - 1, len(text_lines))
    if above < 1:
        return {"added": [], "removed": [[1, 0, text]]}
    line = text_lines[above - 1]
    return {"added": [], "removed": [[above, _utf16(line, len(line)), text]]}


class Mismatch(ValueError):
    """A hunk does not fit the texts it is applied to (`hunk`: which)."""

    def __init__(self, message, hunk):
        ValueError.__init__(self, message)
        self.hunk = hunk


def _keep_ends(text):
    """Text -> its lines split at "\\n" only, each keeping its "\\n"."""
    parts = (text or "").split("\n")
    out = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def _bare(line):
    return line[:-1] if line.endswith("\n") else line


def apply_hunks(base_text, work_text, hunks):
    """`base_text` with these hunks applied (apply_hunks_ops without the operations)."""
    return apply_hunks_ops(base_text, work_text, hunks)[0]


def apply_hunks_ops(base_text, work_text, hunks):
    """(text, ops): `base_text` with these hunks applied, the new lines taken from `work_text`;
    ops are the exact edit operations on `base_text` (journal.py: [offset, deleted, inserted]).
    (for Commit: base is the file at HEAD, work the working-tree file).

    Each hunk must fit both: the base has its old lines at `old_start`, the work
    text has its new lines at `start`; otherwise Mismatch. That the hunks are
    still changes of these texts (and not stale ones that happen to fit) is the
    caller's check (`current`)."""
    base, work = _keep_ends(base_text), _keep_ends(work_text)
    base_bare, work_bare = [_bare(x) for x in base], [_bare(x) for x in work]
    starts = [0]
    for line in base:
        starts.append(starts[-1] + len(line))
    ops = []
    # last first, so the places of those before stay; an insertion and a deletion at one old line in
    # text order (the new text's order), so the last first is the one with the later new line
    for hunk in sorted(hunks, key=lambda x: (x["old_start"], x["start"]), reverse=True):
        o, n, old, new = hunk["old_start"] - 1, hunk["start"] - 1, hunk["old"], hunk["new"]
        if o < 0 or n < 0 or base_bare[o:o + len(old)] != old:
            raise Mismatch("HEAD no longer has the old lines at line {}".format(o + 1), hunk)
        if work_bare[n:n + len(new)] != new:
            raise Mismatch("the file does not have these lines at line {}".format(n + 1), hunk)
        ops.append([starts[o], starts[o + len(old)] - starts[o], "".join(work[n:n + len(new)])])
        base[o:o + len(old)] = work[n:n + len(new)]
    for i in range(len(base) - 1):          # a former last line without "\n" that is no longer last
        if not base[i].endswith("\n"):
            base[i] += "\n"
    text = "".join(base)
    ops.reverse()
    try:
        exact = journal.apply_ops(base_text or "", ops) == text
    except ValueError:
        exact = False
    if not exact and ops:                   # the "\n" above joined two edits: one op over their whole span
        first, last = ops[0][0], ops[-1][0] + ops[-1][1]
        tail = len(base_text or "") - last
        ops = [[first, last - first, text[first:len(text) - tail]]]
    return text, ops


def _key(hunk):
    return hunk["start"], hunk["old_start"], list(hunk["old"]), list(hunk["new"])


def current(hunks_given, old_text, new_text):
    """Whether every hunk given is one of hunks(old_text, new_text) now: a hunk the
    desk showed is still exactly a change of the file, with the same old and new
    lines at the same places. Pieces of one git hunk touch each other, so this,
    not the lines around a hunk, says that it still stands."""
    now = [_key(h) for h in hunks(old_text, new_text)]
    return all(_key(h) in now for h in hunks_given)


def reverse(hunk):
    """A hunk of old -> new as the hunk of new -> old: apply_hunks(work, base,
    [reverse(h)]) puts the base's lines back in the work text (Discard)."""
    return {"start": hunk["old_start"], "old_start": hunk["start"], "old": hunk["new"], "new": hunk["old"]}
