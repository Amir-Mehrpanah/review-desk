"""The edit journal: every write the desk makes to a source file, as exact operations.

A comment anchor is a range in one version of a file (its blob id, anchor.py `base`). When
the file changes through a desk-controlled path, the desk appends an entry here; an anchor
is carried to a later version by following the chain of entries from its blob to the
current one and mapping the range through each entry's operations. Nothing is searched or
guessed: no chain, no placement.

An entry: {file, before, after (git blob ids), ops, by, time}. `ops` is
[[offset, deleted_len, inserted_text], ...]: offsets are character offsets in the `before`
text, ascending and not overlapping; applying all of them gives the `after` text.
`by` is {kind: "editor"|"session"|"desk"|"external", thread?: id}. "external": a write the desk did
not see (another program, git, an editor break, a hook that could not record), found by
`Journal.reconcile` when the file is read and journaled as the character diff from the last
journaled text, so the chain never breaks. The texts of entries are kept as blobs
(<dir>/blobs/<id>, the store's) so the next reconcile has its base.

The journal is <data>/review/<project>/journal.jsonl, one JSON entry per line."""
import collections
import difflib
import json
import os
import re
import tempfile
import time as time_mod

from . import util
from .repo import blob_sha

KINDS = ("editor", "session", "desk", "external")
DIFF_LIMIT = 4_000_000      # largest len(old) * len(new) of a changed middle diffed by character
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


def _pair(text, client, disk):
    """(client', disk', conflicts): the op lists `client` and `disk`, both on `text`, each rebased
    over the other (client' applies to text+disk, disk' to text+client; both give the same merged
    text). `conflicts`: (start, end) of each client replacement in the merged text where the two
    overlapped and differed. Ops that do not overlap shift; an insertion at the same offset on both
    sides puts the disk's first. Ops that overlap (an insertion strictly inside a span counts) form
    a group: the group's span of `text` becomes the client's text for it in client' (the merged text
    has it), and disk' leaves it alone."""
    items = sorted([(o[0], o[1] > 0, 1, i, o) for i, o in enumerate(client)] +
                   [(o[0], o[1] > 0, 0, i, o) for i, o in enumerate(disk)], key=lambda t: t[:4])
    groups = []
    for item in items:
        if groups and item[0] < groups[-1]["hi"]:
            groups[-1]["items"].append(item)
            groups[-1]["hi"] = max(groups[-1]["hi"], item[0] + item[4][1])
        else:
            groups.append({"items": [item], "hi": item[0] + item[4][1]})
    c_out, d_out, flagged = [], [], []
    cdelta = ddelta = 0                      # length change of the client / disk ops of earlier groups
    for group in groups:
        mine = [t[4] for t in group["items"] if t[2] == 1]
        theirs = [t[4] for t in group["items"] if t[2] == 0]
        lo = group["items"][0][0]
        hi = group["hi"]
        if not mine or not theirs:
            for o in mine:
                c_out.append([o[0] + ddelta, o[1], o[2]])
                cdelta += len(o[2]) - o[1]
            for o in theirs:
                d_out.append([o[0] + cdelta, o[1], o[2]])
                ddelta += len(o[2]) - o[1]
            continue

        def made(ops):
            return apply_ops(text[lo:hi], [[o[0] - lo, o[1], o[2]] for o in ops])
        ours, other = made(mine), made(theirs)
        c_len = sum(len(o[2]) - o[1] for o in mine)
        d_len = sum(len(o[2]) - o[1] for o in theirs)
        if ours != other:
            c_out.append([lo + ddelta, len(other), ours])
            flagged.append(len(c_out) - 1)
        cdelta += c_len
        ddelta += d_len
    conflicts, shift = [], 0                 # shift: length change of client' ops before the one looked at
    for i, (offset, deleted, inserted) in enumerate(c_out):
        if i in flagged:
            conflicts.append((offset + shift, offset + shift + len(inserted)))
        shift += len(inserted) - deleted
    return c_out, d_out, conflicts


def transform(text, client_steps, disk_steps):
    """Rebase the client's edits over the disk's: operational transform of exact ops.

    `text` is A. `client_steps`: lists of ops (journal.py), each on the text the one before made,
    the first on A. `disk_steps`: the same for the changes that turned A into B (journal entries'
    ops in order). -> (steps, conflicts): `steps` are lists of ops, each on the text the one before
    made, the first on B, which give the merged text; `conflicts` are (start, end) character
    ranges of the merged text where a client op and a disk op overlapped (the merged text has the
    client's text there). A client op away from every disk op only shifts; none is diffed or
    guessed. ValueError when an op is out of range."""
    disk = [list(map(list, ops)) for ops in disk_steps]
    out, conflicts, now = [], [], text
    for ops in client_steps:
        ops = [list(o) for o in check_ops(len(now), ops)]
        original = ops
        x, row, moved = now, [], []
        for step in disk:
            ops, back, found = _pair(x, ops, step)
            x = apply_ops(x, step)
            moved = [m for m in (map_range(a, b, back) for a, b in moved) if m != DELETED]
            moved += found
            row.append(back)
        conflicts = [m for m in (map_range(a, b, ops) for a, b in conflicts) if m != DELETED] + moved
        out.append(ops)
        disk = row
        now = apply_ops(now, original)
    return out, sorted(conflicts)


def text_id(text):
    return blob_sha(text.encode("utf-8"))


def diff_ops(old, new):
    """Deterministic exact ops (offsets in `old`) that turn `old` into `new`: the common prefix
    and suffix are kept, the middle between them diffed by character (difflib, no junk); a middle
    too large for that is diffed by line, each changed block of lines by character when small
    enough, else replaced whole."""
    if old == new:
        return []
    p, n = 0, min(len(old), len(new))
    while p < n and old[p] == new[p]:
        p += 1
    s = 0
    while s < n - p and old[len(old) - 1 - s] == new[len(new) - 1 - s]:
        s += 1
    a, b = old[p:len(old) - s], new[p:len(new) - s]
    return [[p + o, d, t] for o, d, t in _middle_ops(a, b)]


def _char_ops(a, b):
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [[i1, i2 - i1, b[j1:j2]] for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _middle_ops(a, b):
    if not a or not b or len(a) * len(b) <= DIFF_LIMIT:
        return _char_ops(a, b) if a and b else [[0, len(a), b]]
    la, lb = a.splitlines(keepends=True), b.splitlines(keepends=True)
    starts = [0]
    for line in la:
        starts.append(starts[-1] + len(line))
    out = []
    matcher = difflib.SequenceMatcher(None, la, lb, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        x, y = "".join(la[i1:i2]), "".join(lb[j1:j2])
        if x and y and len(x) * len(y) <= DIFF_LIMIT:
            out += [[starts[i1] + o, d, t] for o, d, t in _char_ops(x, y)]
        else:
            out.append([starts[i1], len(x), y])
    return out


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
        if text is not None:
            self.put_blob(text)
            after = apply_ops(text, entry["ops"])
            if text_id(after) == entry["after"]:
                self.put_blob(after)
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with util.file_lock(self.lock):
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line)
        return entry

    # ---- blobs: the store's (Store.put_blob / Store.blob), same layout -------------
    def put_blob(self, text):
        sha = text_id(text)
        path = os.path.join(self.dir, "blobs", sha)
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        return sha

    def blob(self, sha):
        if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
            return None
        try:
            with open(os.path.join(self.dir, "blobs", sha), encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError:
            return None

    def reconcile(self, file, current, base=None):
        """Journal a write the desk did not see: when the file's current text is not the last
        journaled `after` of `file` (or, with no entry for the file, not `base`, a blob id the
        caller knows it was, e.g. a comment's base), append the exact character diff from that
        text, kept as a blob, to the current text as one entry by kind "external".
        `current` is a function returning the file's text as it is on disk now (None: the file is
        gone, nothing is journaled); it is called under the journal lock, so what is journaled is
        never older than the chain it extends. A str is accepted from a caller that only holds the
        text: it is refused (no entry) when it is an earlier text of the chain (an ancestor of the
        last `after`), since a stale text would journal a backwards diff and a false revert.
        Idempotent and atomic under the journal lock. When the base text is not kept (a gap from
        before blobs were kept) the gap stays: the entry appended has no ops and before == after ==
        the id of the text, so later writes are journaled from it. -> the entry appended, or None."""
        read = current if callable(current) else None
        text = read() if read else current
        if text is None:
            return None
        key = (self.path, file)
        if _SEEN.get(key) == (text_id(text), _size(self.path)):
            return None
        with util.file_lock(self.lock):
            if read:
                text = read()
                if text is None:
                    return None
            now = text_id(text)
            self.put_blob(text)
            chain_ids, last = set(), None
            for entry in self.entries(file):
                chain_ids.update((entry["before"], entry["after"]))
                last = entry["after"]
            if not read and last and now != last and now in chain_ids:
                return None                  # a stale text: never journal backwards
            last = last or base
            added = None
            if last and last != now:
                old = self.blob(last)
                ok = old is not None and text_id(old) == last
                # no base text: the gap stays, and an empty entry on the text makes it the next base
                added = {"file": file, "before": last if ok else now, "after": now,
                         "ops": diff_ops(old, text) if ok else [],
                         "by": {"kind": "external"}, "time": time_mod.strftime("%Y-%m-%dT%H:%M:%S%z")}
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(added, ensure_ascii=False) + "\n")
            if last:
                _SEEN[key] = (now, _size(self.path))
        return added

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


_SEEN = {}          # (journal path, file) -> (text id, journal size) last found reconciled


def _size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return -1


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
