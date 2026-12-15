"""A character range followed through the edit journal (journal.map_through), as a comment
anchor is: the shared store of hitl places (hitl.Places) and grounding marks (grounding.Marks).

A store is one JSON file <data>/review/<project>/<NAME>: {key: {file, base, start, end, anchor,
lost?}}. `base` is the blob id of the file text the range [start, end) is in. A record is made by
one search of its anchor (in the current text, or failing that in a version the journal recorded,
which is then carried to the current text); after that nothing is searched while the anchor
string stays the same: the range is mapped through the journal's ops, and a range whose text was
deleted is lost."""
import os

from . import anchor as anchor_mod
from . import journal as journal_mod
from . import util


KNOWN = 12   # texts kept per record with the range placed in each


def _verbatim(text, words):
    """The spans of the non-overlapping verbatim occurrences of `words` in `text` (as str.count)."""
    out, at = [], text.find(words) if words else -1
    while at >= 0:
        out.append((at, at + len(words)))
        at = text.find(words, at + len(words))
    return out


class Followed:
    """The resolved positions of the hitl places, kept in <data>/review/<project>/hitl-places.json:
    {"<item id>#<place index>": {file, base, start, end, anchor, lost?}}. `base` is the blob id of
    the file text the character range [start, end) is in; later the range follows the text through
    the edit journal (journal.map_through), exactly as a comment anchor does. A record is made by
    one verbatim search of the anchor (in the current text, or failing that in a version the
    journal recorded, which is then carried to the current text); after that nothing is searched
    while the anchor string of the hitl file stays the same."""

    def __init__(self, data_dir, project):
        self.journal = journal_mod.Journal(data_dir, util.safe_name(project))
        self.root = self.journal.dir
        self.path = os.path.join(self.root, self.NAME)
        self.records = util.read_json(self.path, {})
        self.dirty = False

    def save(self):
        if self.dirty:
            os.makedirs(self.root, exist_ok=True)
            util.write_json(self.path, self.records)
            self.dirty = False

    def _blob(self, sha):
        try:
            with open(os.path.join(self.root, "blobs", sha), encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError:
            return None

    def _carry(self, record, text, reconcile=False):
        """(start, end) of the record's range in `text`, journal.DELETED, or None (no recorded
        edits lead from its version to `text`). With `reconcile`, a write the desk did not see is
        journaled first (Journal.reconcile), so the chain holds; only for the side whose text is
        the file's current text (not a possibly older bundle, which would journal a backwards diff)."""
        now = anchor_mod.text_id(text)
        if record["base"] == now:
            return record["start"], record["end"]
        if now in record.get("known", {}):   # this exact text had the range placed: no mapping can improve on it
            return tuple(record["known"][now])
        if reconcile:
            self.journal.reconcile(record["file"], text, base=record["base"])
        chain = self.journal.chain(record["file"], record["base"], now)
        return None if chain is None else journal_mod.map_through(record["start"], record["end"], chain)

    def _recover(self, file, words, text, search, reconcile=False):
        """A record from the newest recorded version of `file` that holds `words` exactly once and
        leads through the journal to `text` with some of the range surviving; else None."""
        seen = set()
        for entry in reversed(self.journal.entries(file)):
            sha = entry["before"]
            if sha in seen:
                continue
            seen.add(sha)
            old = self._blob(sha)
            spans = [] if old is None else search(old)
            if len(spans) != 1:
                continue
            record = {"file": file, "base": sha, "start": spans[0][0], "end": spans[0][1], "anchor": words}
            mapped = self._carry(record, text, reconcile)
            if mapped is not None and mapped != journal_mod.DELETED:
                return record
        return None

    def follow(self, key, file, words, text, search=None, reconcile=False):
        """(start, end) of record `key` (the anchor `words` in `file`) in `text`, or ("lost", why);
        keeps the record. `search(text)` -> the [(start, end)] spans of the anchor (default: its
        verbatim occurrences); it is used only when there is no record for these words yet.
        `reconcile`: `text` is the file's current text, so unseen writes are journaled (see _carry)
        and a stored or rebased record keeps its text as a blob, the base of the next reconcile."""
        search = search or (lambda t: _verbatim(t, words))
        record = self.records.get(key)
        if record and (record.get("anchor") != words or record.get("file") != file):
            record = None
        if record is None:
            spans = search(text)
            hits = len(spans)
            if hits == 1:
                at, end = spans[0]
                record = {"file": file, "base": anchor_mod.text_id(text), "start": at,
                          "end": end, "anchor": words}
            elif hits == 0:
                record = self._recover(file, words, text, search, reconcile)
            if record is None:
                self.records.pop(key, None)
                self.dirty = True
                return "lost", "not found" if not hits else "ambiguous"
        elif record.get("lost") and anchor_mod.text_id(text) not in record.get("known", {}):
            return "lost", "deleted"
        mapped = self._carry(record, text, reconcile)
        if mapped is None:
            return "lost", "no recorded edits"
        if mapped == journal_mod.DELETED:
            self.records[key] = dict(record, lost=True)
            self.dirty = True
            return "lost", "deleted"
        now = anchor_mod.text_id(text)
        known = dict(record.get("known", {}))   # the ranges placed in the texts met, newest last
        known.pop(record["base"], None)
        known[record["base"]] = [record["start"], record["end"]]
        known.pop(now, None)
        known[now] = [mapped[0], mapped[1]]
        new = dict(record, base=now, start=mapped[0], end=mapped[1],
                   known=dict(list(known.items())[-KNOWN:]))
        new.pop("lost", None)
        if new != self.records.get(key):
            if reconcile:
                self.journal.put_blob(text)
            self.records[key] = new
            self.dirty = True
        return mapped
