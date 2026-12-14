"""Anchor a comment to a character range of one version of a file, and carry
the range through the edits made to the file since.

An anchor stores the file, the version of its text the anchor was made against
(`base`: the git blob id of that text, which the comment store keeps under
blobs/<base>), the range `start`..`end` (character offsets in that text), and
for display the 1-based lines, the quoted text and a few characters of context.

The range is carried to the current text through the desk's edit journal
(journal.py, Store.place): exact operations, no diff, no search for the quote.
`relocate` turns the carried range into the place and the rebased anchor.

`place_quote` anchors a comment on text someone states the place of (the
comment agent, after editing the commented text): the quote must occur
verbatim exactly once on the given lines.
"""
import bisect
import difflib
import re

from .repo import blob_sha

CONTEXT = 48
MAX_QUOTE = 600


class AnchorError(Exception):
    pass


def text_id(text):
    """The `base` id of a text: the git blob id of its UTF-8 bytes."""
    return blob_sha(text.encode("utf-8"))


def _line_starts(text):
    return [0] + [m.end() for m in re.finditer("\n", text)]


def _line_of(starts, offset):
    """The 1-based line holding character `offset`."""
    return bisect.bisect_right(starts, offset)


def _range_anchor(text, path, start, end):
    """The anchor of text[start:end]."""
    starts = _line_starts(text)
    return {
        "type": "source",
        "file": path,
        "line": _line_of(starts, start),
        "end_line": _line_of(starts, max(end - 1, start)),
        "quote": text[start:end],
        "before": text[max(0, start - CONTEXT):start],
        "after": text[end:end + CONTEXT],
        "base": text_id(text),
        "start": start,
        "end": end,
    }


def make_range(text, path, start, end):
    """The anchor of text[start:end] (a range known exactly: a PDF selection's words)."""
    return _range_anchor(text, path, start, end)


def make(text, path, line, end_line=None, quote=None, ch=None):
    """Build an anchor in `text` for lines line..end_line (1-based, inclusive).

    `quote` is the selected text and `ch` the column (0-based) on `line` where
    it starts; when `ch` is given, the quote must be exactly there. Without
    `ch`, the quote must occur verbatim exactly once within those lines
    (`_on_lines`); without a quote, the anchor is the text of the lines
    (stripped). Lines outside the file, a quote not there or there more than
    once: AnchorError; nothing is searched for elsewhere. A quote longer than
    MAX_QUOTE is cut to its first MAX_QUOTE characters.
    """
    lines = text.split("\n")
    starts = _line_starts(text)
    quote = (quote or "").strip("\n")
    if ch is not None:
        line = int(line)
        if not 1 <= line <= len(lines) or not 0 <= int(ch) <= len(lines[line - 1]):
            raise AnchorError("the selection is outside the file")
        start = starts[line - 1] + int(ch)
        if not quote or text[start:start + len(quote)] != quote:
            raise AnchorError("the selected text is not at that place in the file")
        return _range_anchor(text, path, start, start + min(len(quote), MAX_QUOTE))
    line = int(line)
    end_line = int(end_line or line)
    lo, hi, where = _block(text, path, line, end_line)
    if quote.strip():
        start = _on_lines(text, quote, lo, hi, where)
        return _range_anchor(text, path, start, start + min(len(quote), MAX_QUOTE))
    block = text[lo:hi]
    start = lo + len(block) - len(block.lstrip())
    out = _range_anchor(text, path, start, start + min(len(block.strip()), MAX_QUOTE))
    if not block.strip():
        out["line"], out["end_line"] = line, end_line
    return out


def _block(text, path, line, end_line):
    """Lines line..end_line of `text` -> (start, end, "path:lines"); AnchorError
    when they are not lines of the file."""
    count = text.count("\n") + 1
    if not 1 <= line <= end_line <= count:
        raise AnchorError("lines {}-{} are outside {} ({} lines)".format(line, end_line, path, count))
    starts = _line_starts(text)
    hi = starts[end_line] - 1 if end_line < count else len(text)
    return starts[line - 1], hi, "{}:{}".format(path, line if end_line == line else "{}-{}".format(line, end_line))


def _on_lines(text, quote, lo, hi, where):
    """The offset of the one verbatim occurrence of `quote` inside text[lo:hi];
    AnchorError when it is not there or is there more than once."""
    found, at = [], text.find(quote, lo)
    while 0 <= at and at + len(quote) <= hi:
        found.append(at)
        at = text.find(quote, at + 1)
    if not found:
        raise AnchorError("the quote does not occur verbatim on {}".format(where))
    if len(found) > 1:
        raise AnchorError("the quote occurs {} times on {}; quote more of the text".format(len(found), where))
    return found[0]


def place_quote(text, path, quote, line, end_line=None):
    """The anchor of `quote` in `text`, where it occurs verbatim exactly once
    within lines line..end_line (1-based, inclusive; end_line defaults to line).
    For a place someone states (Claude after editing the commented text):
    nothing is searched for beyond those lines. AnchorError when the quote is
    not there or is there more than once."""
    if not (quote or "").strip():
        raise AnchorError("the quote is empty")
    lo, hi, where = _block(text, path, int(line), int(end_line or line))
    start = _on_lines(text, quote, lo, hi, where)
    out = _range_anchor(text, path, start, start + len(quote))
    out["orig_line"] = out["line"]
    return out


# ---- placing an anchor in the current text -----------------------------------------
REASONS = {"deleted": "its text was deleted",
           "unplaced": "the file was changed in a way the desk did not record"}


def unplaced():
    """The place of an anchor that cannot be carried to the current text: no recorded edits lead
    from its base to it (journal.py). The anchor is kept as it is; nothing is searched for."""
    return {"status": "unplaced", "reason": REASONS["unplaced"]}


def removed():
    return {"status": "removed", "reason": REASONS["deleted"]}


def relocate(text, anchor, start, end):
    """The anchor's range, now [start, end) in `text` (the current text of its file; the caller
    carried it there: the anchor's own range when its base is `text`, else through the journal).

    -> (at, rebased). `at` is {"line", "ch", "end_line", "end_ch", "status"}: the range in `text`
    (lines 1-based, columns 0-based, the end exclusive and on end_line), status "exact" (it starts
    on the line it was commented on) or "moved" (lines were added or removed above it since: `orig_line`).
    `rebased` is the anchor made against `text` (to store, keeping `text` under its base), or None
    when the anchor's base is `text` already."""
    old_line = int(anchor.get("line") or 1)
    made_line = int(anchor.get("orig_line") or old_line)   # the line the comment was made on
    rebased = _range_anchor(text, anchor.get("file"), start, end)
    rebased["orig_line"] = made_line
    starts = _line_starts(text)
    line = rebased["line"]
    end_line = rebased["end_line"] if end > start else line
    at = {"line": line, "ch": start - starts[line - 1], "end_line": end_line,
          "end_ch": end - starts[end_line - 1], "status": "exact" if line == made_line else "moved"}
    if anchor.get("base") == rebased["base"] and "start" in anchor:
        return at, None
    return at, {**anchor, **rebased}


def occurrences(text, words):
    """Every place where `words` occurs verbatim in `text`.
    -> [(first line, last line)], 1-based. For anchors that are only a phrase
    (hitl places, grounding records): they are placed only where there is one."""
    if not (words or "").strip():
        return []
    starts = _line_starts(text)
    out, at = [], text.find(words)
    while at >= 0:
        out.append((_line_of(starts, at), _line_of(starts, at + max(len(words) - 1, 0))))
        at = text.find(words, at + 1)
    return out


def line_map(published, current):
    """For each line of `current` (1-based index; entry 0 unused), the line of
    `published` it is (the same text, kept in place by the diff), or 0 for a line
    that is new or changed: no nearby line stands in for it. Used to run forward
    search on an edited file against the SyncTeX index of the published one.
    """
    a = published.split("\n")
    b = current.split("\n")
    out = [0] * (len(b) + 1)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(j2 - j1):
                out[j1 + k + 1] = i1 + k + 1
    return out
