"""Exact PDF places of a diff's changed words, for the diff underline (like a word
processor's track changes): from the build's word marks (commentmarks.py: each
marked word's start and end, typeset, on its baseline), never estimated.

`places` takes each hunk's words (diff.changes: the added ranges and the removed
texts in the saved file) and gives each hunk its marks:

- {"kind": "added", "page", "x0", "x1", "y", "down"}: a marked word that starts in
  an added range, from its start mark to its end mark (one typeset line);
- {"kind": "removed", "page", "x", "y", "up", "down", "text"}: a removed text at the
  end mark of the word right before its place, or else at the start mark of the
  word right after it (only whitespace or ties between).

(PDF points, y up from the page's bottom, `y` the baseline, `up` and `down` the
line's extent above and below it.) The saved file's lines are taken to the built
file's through anchor.line_map (only a line with the same text); the words are
used only when the build compiled the text they were marked in. Anything else is
not drawn: a line the build did not have, a word without a start or an end mark
(math, a command's argument, a caption, a footnote, a table, a file with no word
marks), a word broken across two lines, a removed text with no marked word right
next to its place.
"""
import bisect

from . import anchor

SPACE = " \t\r\n~"


def _chars(line, units):
    """A UTF-16 column of `line` -> its character index."""
    at = 0
    for i, ch in enumerate(line):
        if at >= units:
            return i
        at += 2 if ord(ch) > 0xFFFF else 1
    return len(line)


def places(changes, words, name, published, text, line_map=None):
    """The PDF marks of each hunk's `changes` (diff.changes, lines of the saved file
    `text`) in file `name`, from `words` (commentmarks.Words of the build) when the
    build compiled `published`. `line_map`: anchor.line_map(published, text), None
    when they are the same. -> [[mark]] (see the module docstring)."""
    entry = words.in_file(name) if published is not None else None
    if not entry or entry[0] != anchor.text_id(published):
        return [[] for _ in changes]
    _base, starts, order, ends_at = entry
    saved = text.split("\n")
    built = [0]
    for line in published.split("\n"):
        built.append(built[-1] + len(line) + 1)

    def offset(n, units):
        """Saved line n, UTF-16 column -> the offset in the built text, or None."""
        m = n if line_map is None else (line_map[n] if 0 < n < len(line_map) else 0)
        if not m or not 0 < n <= len(saved) or m >= len(built):
            return None
        return built[m - 1] + _chars(saved[n - 1], units)

    def mark(k):
        return words.marks[k] if k is not None else None

    out = []
    for change in changes:
        mine, seen = [], set()
        for n, a, b in change.get("added", []):
            o1, o2 = offset(n, a), offset(n, b)
            if o1 is None:
                continue
            for i in range(bisect.bisect_left(starts, o1), bisect.bisect_left(starts, o2)):
                w = order[i]
                m0, m1 = mark(words.start_of.get(w)), mark(words.end_of.get(w))
                if w in seen or not m0 or not m1 or m0[1] != m1[1] or m0[3] != m1[3] or m1[2] <= m0[2]:
                    continue
                seen.add(w)
                mine.append({"kind": "added", "page": m0[1], "x0": m0[2], "x1": m1[2], "y": m0[3], "down": m0[5]})
        for n, ch, removed in change.get("removed", []):
            p = offset(n, ch)
            if p is None:
                continue
            q, r = p, p
            while q > 0 and published[q - 1] in SPACE:
                q -= 1
            while r < len(published) and published[r] in SPACE:
                r += 1
            before = [mark(words.end_of.get(w)) for w in ends_at.get(q, [])]
            i = bisect.bisect_left(starts, r)
            after = [mark(words.start_of.get(order[i]))] if i < len(starts) and starts[i] == r else []
            at = next((m for m in before + after if m), None)
            if at:
                mine.append({"kind": "removed", "page": at[1], "x": at[2], "y": at[3], "up": at[4], "down": at[5],
                             "text": removed})
        out.append(mine)
    return out
