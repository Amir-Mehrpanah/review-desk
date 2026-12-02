"""Anchor a comment to a character range of one version of a file, and carry
the range through the edits made to the file since.

An anchor stores the file, the version of its text the anchor was made against
(`base`: the git blob id of that text, which the comment store keeps under
blobs/<base>), the range `start`..`end` (character offsets in that text), and
for display the 1-based lines, the quoted text and a few characters of context.

`relocate` diffs the base text against the current text and maps the range's
two edges through the diff (as in Overleaf): no search for the quote, no
similarity, no nearest line. A comment stays on its text while the text is
edited and is removed only when all of its text is deleted. An anchor without
a base (made before bases existed) is kept only when its context before, quote
and context after, joined, occur exactly once in the current text.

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
# Above this many token pairs a changed block of lines is not diffed token by
# token: the whole block counts as replaced (a bound on time, not a guess).
MAX_TOKEN_PAIRS = 4_000_000
_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")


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


# ---- the diff ---------------------------------------------------------------------
def _tokens(text, lo, hi):
    """Words, runs of white space and single other characters of text[lo:hi],
    as [(start, end)] covering it."""
    return [(m.start(), m.end()) for m in _TOKEN.finditer(text, lo, hi)]


def opcodes(old, new):
    """Character-level opcodes (tag, a1, a2, b1, b2) turning `old` into `new`,
    covering both texts: lines are diffed first, then, inside each block of
    replaced lines, the tokens (_tokens). Deterministic: difflib.SequenceMatcher
    with autojunk off."""
    a_lines, b_lines = old.splitlines(keepends=True), new.splitlines(keepends=True)
    a_starts, b_starts = [0], [0]
    for item in a_lines:
        a_starts.append(a_starts[-1] + len(item))
    for item in b_lines:
        b_starts.append(b_starts[-1] + len(item))
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False).get_opcodes():
        a1, a2, b1, b2 = a_starts[i1], a_starts[i2], b_starts[j1], b_starts[j2]
        if tag != "replace":
            out.append((tag, a1, a2, b1, b2))
            continue
        ta, tb = _tokens(old, a1, a2), _tokens(new, b1, b2)
        if len(ta) * len(tb) > MAX_TOKEN_PAIRS:
            out.append(("replace", a1, a2, b1, b2))
            continue
        matcher = difflib.SequenceMatcher(None, [old[s:e] for s, e in ta], [new[s:e] for s, e in tb], autojunk=False)
        for t, k1, k2, l1, l2 in matcher.get_opcodes():
            c1 = ta[k1][0] if k1 < len(ta) else a2
            c2 = ta[k2 - 1][1] if k2 > k1 else c1
            d1 = tb[l1][0] if l1 < len(tb) else b2
            d2 = tb[l2 - 1][1] if l2 > l1 else d1
            out.append((t, c1, c2, d1, d2))
    return out


def _map_point(ops, p, left):
    """Map offset `p` of the old text. `left`: p starts a range (the op holding
    old[p] decides); else p ends one (the op holding old[p-1] decides). In
    changed text a start goes to the start of the replacement, an end to its end."""
    for tag, a1, a2, b1, b2 in ops:
        if a1 < a2 and (a1 <= p < a2 if left else a1 < p <= a2):
            return b1 + (p - a1) if tag == "equal" else (b1 if left else b2)
    return ops[-1][4] if ops else 0          # the end of the old text


def map_range(old, new, start, end):
    """Map old[start:end] to `new` through the diff, edge by edge (as in
    Overleaf). -> (new start, new end, how).

    The start goes where the diff takes old[start]: in unchanged text by its
    offset, in changed text to the start of what replaced it; the end likewise,
    to the end of what replaced old[end-1]. So text inserted strictly inside the
    range extends it, text deleted inside shrinks it, and text inserted at an
    edge stays outside.

    how: "same" (no change inside the range), "edited" (something inside it was
    changed and some of its text, white space aside, is unchanged) or "deleted"
    (none of its text survives, only white space at most: an empty range at the
    deletion point). An empty range is deleted
    when changed text surrounds its point.
    """
    ops = opcodes(old, new)
    edited = survives = False
    for tag, a1, a2, b1, b2 in ops:
        if end > start:
            inside = (a1 < end and a2 > start) if a1 < a2 else start < a1 < end
        else:
            inside = a1 < start < a2
        if not inside:
            continue
        if tag == "equal":
            survives = survives or bool(old[max(a1, start):min(a2, end)].strip())
        else:
            edited = True
    new_start = _map_point(ops, start, left=True)
    new_end = max(new_start, _map_point(ops, end, left=False)) if end > start else new_start
    if not edited:
        return new_start, new_end, "same"
    if not survives or new_end == new_start:
        return new_start, new_start, "deleted"
    return new_start, new_end, "edited"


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
REASONS = {"deleted": "its text was deleted", "gone": "its text is no longer in the file"}


def relocate(text, anchor, base_text=None):
    """Place `anchor` in `text`, the current text of its file. `base_text` is the
    text its `base` names (None when the anchor has no base or the text is not kept).

    The range is mapped through the diff edge by edge (map_range, as in
    Overleaf): the comment stays on its text while the text is edited, and
    goes only when all of its text is deleted. Nothing is searched for.

    -> (at, rebased). `at` is {"line", "ch", "end_line", "end_ch", "status"}:
    the range in `text` (lines 1-based, columns 0-based, the end exclusive and
    on end_line), with status
       "exact"    the range starts on the line it was commented on,
       "moved"    lines were added or removed above it (since the comment was
                  made: `orig_line`),
    or {"status": "removed", "reason"} (REASONS): all of its text was deleted,
    or an anchor without a base whose before + quote + after does not occur
    exactly once.
    `rebased` is the anchor made against `text` (to store, keeping `text` under
    its base), or None when the anchor's base is `text` already or it is removed.
    """
    old_line = int(anchor.get("line") or 1)
    made_line = int(anchor.get("orig_line") or old_line)   # the line the comment was made on
    if base_text is not None and "start" in anchor:
        if anchor.get("base") == text_id(text):
            new_start, new_end = int(anchor["start"]), int(anchor["end"])
        else:
            new_start, new_end, how = map_range(base_text, text, int(anchor["start"]), int(anchor["end"]))
            if how == "deleted":
                return {"status": "removed", "reason": REASONS["deleted"]}, None
    else:
        before, quote = anchor.get("before") or "", anchor.get("quote") or ""
        context = before + quote + (anchor.get("after") or "")
        at = text.find(context) if context else -1
        if at < 0 or text.find(context, at + 1) >= 0:
            return {"status": "removed", "reason": REASONS["gone"]}, None
        new_start = at + len(before)
        new_end = new_start + len(quote)
    rebased = _range_anchor(text, anchor.get("file"), new_start, new_end)
    rebased["orig_line"] = made_line
    starts = _line_starts(text)
    line = rebased["line"]
    end_line = rebased["end_line"] if new_end > new_start else line
    at = {"line": line, "ch": new_start - starts[line - 1], "end_line": end_line,
          "end_ch": new_end - starts[end_line - 1], "status": "exact" if line == made_line else "moved"}
    if anchor.get("base") == rebased["base"] and "start" in anchor:
        return at, None
    if "start" in anchor and text[new_start:new_end] == (base_text or "")[int(anchor["start"]):int(anchor["end"])]:
        rebased.pop("quote")             # the same text: keep the stored quote (it may be cut short)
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
