"""The edit journal: every write the desk makes to a source file, as exact operations.

A comment anchor is a range in one version of a file (its blob id, anchor.py `base`). When
the file changes through a desk-controlled path, the desk appends an entry here; an anchor
is carried to a later version by following the chain of entries from its blob to the
current one and mapping the range through each entry's operations. Nothing is searched or
guessed: no chain, no placement.

An entry: {file, before, after (git blob ids), ops, by, time}. `ops` is
[[offset, deleted_len, inserted_text], ...]: offsets are character offsets in the `before`
text, ascending and not overlapping; applying all of them gives the `after` text.
`by` is {kind: "editor"|"session"|"desk", thread?: id}.

The journal is <data>/review/<project>/journal.jsonl, one JSON entry per line."""
import collections
import json
import os
import time as time_mod

from . import util

KINDS = ("editor", "session", "desk")
DELETED = "deleted"


def check_ops(text_len, ops):
    """Raise ValueError unless every op is [offset, deleted_len, inserted_text] inside a text of
    `text_len` characters, the ops ascending and not overlapping."""
    last = 0
    for op in ops:
        if not (isinstance(op, (list, tuple)) and len(op) == 3):
            raise ValueError("bad op {!r}".format(op))
        offset, deleted, inserted = op
        if not (isinstance(offset, int) and isinstance(deleted, int) and isinstance(inserted, str)):
            raise ValueError("bad op {!r}".format(op))
        if offset < last or deleted < 0 or offset + deleted > text_len:
            raise ValueError("op {!r} out of range (text has {} characters, previous op ended at {})".format(
                op, text_len, last))
        last = offset + deleted
    return ops


def apply_ops(text, ops):
    """`text` with the ops applied (all offsets in `text`); ValueError when one is out of range."""
    check_ops(len(text), ops)
    out, at = [], 0
    for offset, deleted, inserted in ops:
        out.append(text[at:offset])
        out.append(inserted)
        at = offset + deleted
    out.append(text[at:])
    return "".join(out)


def map_range(start, end, ops):
    """The range [start, end) of the before text, as (start, end) in the after text, or "deleted".

    Edits before the range shift it; an insertion at its start goes before it, at its end
    after it; edits strictly inside change its extent; an op that replaces exactly
    [start, end) maps the range onto the inserted text. An op whose deleted span contains the
    range maps it onto the op's whole inserted text. An op that cuts across one boundary keeps
    the part of the range outside the op and extends the range on that side to cover the op's
    inserted text (a cut at the start puts the start at the op's output start, a cut at the
    end puts the end at the op's output end). "deleted" only when no text of the range
    survives: all of it deleted by ops that insert nothing."""
    if not 0 <= start <= end:
        raise ValueError("bad range [{}, {})".format(start, end))
    check_ops(max([end] + [o[0] + o[1] for o in ops]), ops)
    new_start = new_end = None
    delta = 0                                    # the length change of the ops passed so far
    for offset, deleted, inserted in ops:
        stop, change = offset + deleted, len(inserted) - deleted
        if new_start is None:
            if stop <= start:
                pass                             # wholly before the start
            elif offset < start:
                new_start = offset + delta           # the start is cut: the op's output joins the range
            else:
                new_start = start + delta
        if new_end is None:
            if stop <= end and (deleted > 0 or offset < end):
                pass                             # wholly before the end (an insertion at it is after)
            elif offset < end < stop:
                new_end = offset + delta + len(inserted)    # the end is cut: the op's output joins the range
            else:
                new_end = end + delta
        if new_start is not None and new_end is not None:
            break
        delta += change
    if new_start is None:
        new_start = start + delta
    if new_end is None:
        new_end = end + delta
    if start < end and new_start >= new_end:
        return DELETED
    return new_start, max(new_start, new_end)


class Journal:
    """The journal of one project: `append(entry)` and `chain(file, a, b)`."""

    def __init__(self, data_dir, project):
        self.dir = os.path.join(data_dir, "review", project)
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.lock = os.path.join(self.dir, ".journal.lock")

    def append(self, entry):
        """Record `entry` ({file, before, after, ops, by, time?}; `time` defaults to now). Its ops
        are checked for shape, and for range when `text` (the before text) is given as a key,
        which is not stored. Returns the stored entry."""
        entry = dict(entry)
        text = entry.pop("text", None)
        for key in ("file", "before", "after", "ops", "by"):
            if key not in entry:
                raise ValueError("journal entry lacks " + key)
        by = entry["by"]
        if not isinstance(by, dict) or by.get("kind") not in KINDS:
            raise ValueError("bad journal entry source {!r}".format(by))
        check_ops(len(text) if text is not None else float("inf"), entry["ops"])
        entry["ops"] = [list(op) for op in entry["ops"]]
        entry.setdefault("time", time_mod.strftime("%Y-%m-%dT%H:%M:%S%z"))
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with util.file_lock(self.lock):
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line)
        return entry

    def entries(self, file=None):
        """The journal's entries in order (those of `file` when given)."""
        out = []
        try:
            with open(self.path, encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        entry = json.loads(line)
                        if file is None or entry.get("file") == file:
                            out.append(entry)
        except FileNotFoundError:
            pass
        return out

    def chain(self, file, a, b):
        """The entries leading from blob `a` to blob `b` of `file`, in order ([] when a == b),
        or None when the journal has no such chain. Exact blob ids only; of several chains
        the shortest, the earliest recorded first."""
        if a == b:
            return []
        by_before = collections.defaultdict(list)
        for entry in self.entries(file):
            by_before[entry["before"]].append(entry)
        seen, queue = {a}, collections.deque([(a, [])])
        while queue:
            blob, path = queue.popleft()
            for entry in by_before.get(blob, ()):
                if entry["after"] == b:
                    return path + [entry]
                if entry["after"] not in seen:
                    seen.add(entry["after"])
                    queue.append((entry["after"], path + [entry]))
        return None


def map_through(start, end, chain):
    """map_range through every entry of a chain in turn: (start, end) or "deleted"."""
    for entry in chain:
        mapped = map_range(start, end, entry["ops"])
        if mapped == DELETED:
            return DELETED
        start, end = mapped
    return start, end


def session_rewrite(start, end, chain, thread):
    """What the sessions of `thread` did to the range [start, end) of the first text of `chain`:
    (touched, spans). `touched`: one of their entries deleted or changed text inside the range
    (as it then stood). `spans`: the text those entries inserted, as merged (start, end) ranges
    in the last text of the chain (inserted text later deleted is gone from them)."""
    touched, spans, rng = False, [], (start, end)
    for entry in chain:
        ops = entry["ops"]
        mine = entry["by"].get("kind") == "session" and entry["by"].get("thread") == thread
        if mine and rng != DELETED:
            lo, hi = rng
            touched = touched or any((o > lo and o < hi) if d == 0 else (o < hi and o + d > lo)
                                     for o, d, _ in ops)
        elif mine:
            touched = touched or bool(ops)       # the range was already deleted: nothing more to say
        kept = []
        for a, b in spans:
            mapped = map_range(a, b, ops)
            if mapped != DELETED:
                kept.append(mapped)
        spans = kept
        if mine:
            delta = 0
            for offset, deleted, inserted in ops:
                if inserted:
                    spans.append((offset + delta, offset + delta + len(inserted)))
                delta += len(inserted) - deleted
        if rng != DELETED:
            rng = map_range(rng[0], rng[1], ops)
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return touched, merged
