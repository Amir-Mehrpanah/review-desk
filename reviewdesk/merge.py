"""Three-way merge of a source file by paragraph: the edits that turned `base`
into `mine` (the editor's) and into `theirs` (the file on disk now: an agent,
VS Code) are put together.

A paragraph is a block of lines between blank lines; a heading, a \\paragraph
line or a "% plan:" marker written on the lines above the text, with no blank
line between, is part of that block. Edits in different paragraphs always
merge, also when the paragraphs are next to each other. Only a paragraph that
both sides changed, and changed differently, is a conflict: everything else is
merged, and the conflicting paragraphs are named by their lines.

The file is cut into blocks and runs of blank lines (separators), and the two
sides are diffed against the base block by block (difflib): a change is a range
of base blocks replaced by others. Two changes conflict only when their base
ranges overlap and the two sides' texts for that range differ; paragraphs both
sides add at one place are both kept, the disk's first.
"""
import difflib


def blocks(text):
    """`text` -> its blocks and separators, in order; "".join(blocks(t)) == t."""
    out, cur, blank = [], [], None
    for line in text.splitlines(keepends=True):
        is_blank = not line.strip()
        if cur and is_blank != blank:
            out.append("".join(cur))
            cur = []
        cur.append(line)
        blank = is_blank
    if cur:
        out.append("".join(cur))
    return out


def _changes(base, side):
    """The changes of `side` against `base` (lists of blocks): [(i1, i2, new blocks)]."""
    matcher = difflib.SequenceMatcher(None, base, side, autojunk=False)
    return [(i1, i2, side[j1:j2]) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _overlap(a, b):
    if a[0] == a[1] and b[0] == b[1]:
        return a[0] == b[0]                        # two insertions at one place
    return a[0] < b[1] and b[0] < a[1]


def _text_of(base, changes, lo, hi):
    """The base blocks lo..hi with `changes` (all inside lo..hi) made."""
    out, at = [], lo
    for i1, i2, new in sorted(changes, key=lambda c: (c[0], c[1])):
        out.extend(base[at:i1])
        out.extend(new)
        at = i2
    out.extend(base[at:hi])
    return out


def _lines(parts):
    return sum(p.count("\n") for p in parts) + (1 if parts and not parts[-1].endswith("\n") else 0)


def merge(base, mine, theirs):
    """-> {"text": the merged text with mine in a conflicting paragraph (for the editor),
           "written": the merged text with theirs there (safe to write),
           "conflicts": [{"start", "end"}: 1-based lines of each conflicting paragraph in "text"],
           "ops": the edit operations (journal.py) that turn `theirs` into "written"}"""
    old = blocks(base)
    tagged = sorted([(c, "mine") for c in _changes(old, blocks(mine))] +
                    [(c, "theirs") for c in _changes(old, blocks(theirs))],
                    key=lambda t: (t[0][0], t[0][1]))
    groups = []                                   # overlapping changes, in base order
    for change, side in tagged:
        if groups and any(_overlap(change, c) for c, _ in groups[-1]):
            groups[-1].append((change, side))
        else:
            groups.append([(change, side)])
    text, written, conflicts, at = [], [], [], 0
    ops, written_len, delta = [], 0, 0              # delta: the length change of `ops` so far
    for group in groups:
        lo = min(c[0] for c, _ in group)
        hi = max(c[1] for c, _ in group)
        text.extend(old[at:lo])
        written.extend(old[at:lo])
        written_len += sum(len(b) for b in old[at:lo])
        ours = _text_of(old, [c for c, s in group if s == "mine"], lo, hi)
        other = _text_of(old, [c for c, s in group if s == "theirs"], lo, hi)
        sides = {s for _, s in group}
        if sides == {"mine"}:
            other = ours
        elif sides == {"theirs"}:
            ours = other
        elif ours == other:
            pass
        elif lo == hi:                             # both add paragraphs in one gap: both kept, the disk's first
            other = ours = [b for c, s in group if s == "theirs" for b in c[2]] + \
                           [b for c, s in group if s == "mine" for b in c[2]]
        else:
            a, b = 0, len(ours)                    # the paragraphs' lines, not the blank lines around them
            while a < b and not ours[a].strip():
                a += 1
            while b > a and not ours[b - 1].strip():
                b -= 1
            start = _lines(text) + _lines(ours[:a]) + 1
            conflicts.append({"start": start, "end": start + max(_lines(ours[a:b]), 1) - 1})
        text.extend(ours)
        written.extend(other)
        had = "".join(_text_of(old, [c for c, s in group if s == "theirs"], lo, hi))   # in `theirs` now
        now = "".join(other)
        if had != now:
            cut = 0                                 # the text both share at either end is not an edit
            while cut < min(len(had), len(now)) and had[cut] == now[cut]:
                cut += 1
            end = 0
            while end < min(len(had), len(now)) - cut and had[len(had) - 1 - end] == now[len(now) - 1 - end]:
                end += 1
            ops.append([written_len + cut - delta, len(had) - cut - end, now[cut:len(now) - end]])
            delta += len(now) - len(had)
        written_len += len(now)
        at = hi
    text.extend(old[at:])
    written.extend(old[at:])
    return {"text": "".join(text), "written": "".join(written), "conflicts": conflicts, "ops": ops}
