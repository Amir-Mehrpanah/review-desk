"""Citation grounding records (docs/grounding-format.md) into the bundle.

The citation-grounding skill writes `<project root>/cited_papers/grounding.json`:
one record per (\\cite, key) with a verdict on whether the cited paper supports
the claim. `publish` (full and --plan-only) reads it, finds each record's
\\cite in the bundle's sources by find_cite's exact rules (the anchor verbatim,
\\cite key lists aside, and exactly once; else the only live \\cite of the key; else nowhere: no
nearest line, no similar text, no other cite), and writes the result as
grounding.json:

    {"version": 1, "path", "papers": {...}, "citations": [record + {
        "file"            the path among the bundle's sources (or as given),
        "rule"            a | b | c (find_cite),
        "line"            the line of the \\cite, 1-based; None for rule c,
        "anchor_status"   found | moved | not found | ambiguous | no cite in anchor
                          | no file,
        "stale"           true when the claim no longer matches the text,
        "stale_reason"    why (claim changed, the sentence changed, ...); for rule c
                          a statement about the build's source, or pdf_reason()'s
                          when the record places in the file on disk,
        "editor"          the same rules against the file the editor shows
                          (editor_place): {sha, rule, line, from, ch, stale,
                          stale_reason} (from, ch: the columns where its \\cite
                          starts and ends),
                          its rule c reasons about the file on disk,
        "paper_status"    papers[key].status when given; missing and mismatch
                          (the downloaded PDF is not the cited work) make the
                          verdict unavailable,
        "cite"            {nth, count, key_index, keys}: which \\cite of its line
                          (0-based, of `count`) holds the key, and where the
                          key is in its key list; the page uses it to find
                          the rendered label,
        "at"              [{page, x, y, size}]: where the build typeset this
                          \\cite (citemarks.py): PDF points from the page's
                          bottom left, the label's right end on its baseline;
                          empty when the build has no mark for it or the record
                          is not placed}],
     "unchecked": {"pdf": [item + {"at"}], "editor": [item]},
     "titles": {key: title}}

`titles` (bib_titles): each entry's title in the .bib files among the bundle's sources,
the hover's fallback for a key the build's .bbl (bib.json) does not have: a key the
build did not cite (a part left out of the build, a key typed since the last full build).

`unchecked` (unchecked()): every live citation of the skill's commands (SKILL_CITE,
as the citation-grounding skill's collect.py lists them), one item per key, that no
record grounds as the text reads now (a record placed by rule a whose claim is
unchanged): {"state" unchecked | placeholder (a key starting todo/TODO), "ident"
(file:line:nth:key, the request's handle), "file", "key", "line", "from", "ch", "cite",
"sha" (the blob id of the text it was found in), "previous" (the earlier record
placed there by rule b or stale: its verdict, quote, ...)}. "pdf" is found in the
bundle's sources (with `at` from citemarks), "editor" in the files on disk (server).

A missing file gives {"citations": []}; a broken one raises GroundingError.
"""
import functools
import json
import os
import re

from . import bib as bib_mod
from . import follow
from . import repo

FILE = os.path.join("cited_papers", "grounding.json")
VERDICTS = ("grounded", "partial", "ungrounded", "unavailable")
CITE = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}")
# the citation commands the citation-grounding skill collects (its collect.py's CITE)
SKILL_CITE = re.compile(
    r"\\(?:cite|citep|citet|citealp|citealt|parencite|textcite|autocite|footcite)\*?"
    r"\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
FIELDS = ("id", "key", "claim", "claim_sha256", "verdict", "quote", "page", "explanation", "checked",
          "accepted", "assessed")   # accepted, assessed: the user marked it supported (the check said `assessed`)


class GroundingError(Exception):
    pass


def empty():
    return {"version": 1, "path": None, "papers": {}, "citations": []}


def is_placeholder(key):
    """A placeholder key (\\cite{todo...}): the skill suggests citations for it first."""
    return str(key).lower().startswith("todo")


def ident(name, line, nth, key):
    """The handle of one (\\cite, key) at an exact place: a pending request's key."""
    return "{}:{}:{}:{}".format(name, line, nth, key)


def detect(text):
    """Every live citation of the skill's commands in `text` (live_cites: not in a
    comment or a verbatim-like environment), one entry per key -> [{"key", "line",
    "from", "ch", "start", "end", "cite": {nth, count, key_index, keys}}]."""
    out = []
    for c in live_cites(text):
        if not SKILL_CITE.fullmatch(text[c["start"]:c["end"]]):
            continue
        for i, key in enumerate(c["keys"]):
            out.append({"key": key, "line": c["line"], "from": c["from"], "ch": c["ch"], "start": c["start"], "end": c["end"],
                        "cite": {"nth": c["nth"], "count": c["count"], "key_index": i, "keys": c["keys"]}})
    return out


def fresh(place):
    """A record's place (find_cite's fields) that shows its verdict: rule a, claim unchanged."""
    return bool(place) and place.get("rule") == "a" and not place.get("stale")


PREVIOUS = ("id", "verdict", "quote", "page", "claim", "explanation", "checked", "accepted", "assessed", "paper_status")


def unchecked(name, text, sha, placed, by):
    """The citations of file `name` (its `text`, blob id `sha`) that no record grounds
    as the text reads now. `placed`: [(record, place)] for this file, place with
    rule, stale, line and `by` ("nth" or "ch") to say which \\cite of the line.
    -> [item] (see the module docstring); a record placed there but not fresh
    becomes the item's `previous`."""
    out = []
    for d in detect(text):
        slot = d["cite"]["nth"] if by == "nth" else d["ch"]
        here = [(r, p) for r, p in placed if r.get("key") == d["key"] and p and p.get("line") == d["line"]
                and p.get(by) == slot]
        if any(fresh(p) for r, p in here):
            continue
        item = {"state": "placeholder" if is_placeholder(d["key"]) else "unchecked",
                "ident": ident(name, d["line"], d["cite"]["nth"], d["key"]), "file": name, "key": d["key"],
                "line": d["line"], "from": d["from"], "ch": d["ch"], "cite": d["cite"], "sha": sha}
        if here:
            r, p = here[0]
            item["previous"] = dict({k: r[k] for k in PREVIOUS if r.get(k) is not None},
                                    stale_reason=p.get("stale_reason") or "the sentence changed since the check")
        out.append(item)
    return out


def unchecked_pdf(data, files, read_source, marks=None):
    """unchecked() over the bundle's .tex sources, the records as `data` placed them
    there, each item with `at` from citemarks. -> the "pdf" list."""
    where = citemarks_index(marks)
    out = []
    for name in sorted(f for f in files if f.endswith(".tex")):
        text = read_source(name)
        if text is None:
            continue
        placed = [(c, {"rule": c.get("rule"), "stale": c.get("stale"), "line": c.get("line"),
                       "stale_reason": c.get("stale_reason"), "nth": (c.get("cite") or {}).get("nth")})
                  for c in data["citations"] if c.get("file") == name]
        for item in unchecked(name, text, repo.blob_sha(text.encode("utf-8")), placed, "nth"):
            item["at"] = [{k: m[k] for k in ("page", "x", "y", "size")}
                          for m in where.get((name, item["line"], item["cite"]["nth"]), [])]
            out.append(item)
    return out


def unchecked_editor(data, texts):
    """unchecked() over the files on disk, `texts`: {name: (text, sha)}, the records
    as their `editor` places put them there. -> the "editor" list."""
    out = []
    for name in sorted(texts):
        text, sha = texts[name]
        placed = [(c, c.get("editor")) for c in data["citations"] if c.get("file") == name]
        out.extend(unchecked(name, text, sha, placed, "ch"))
    return out


def squeeze(text):
    """`text` with all whitespace removed: unsaved text is compared so (None stays None)."""
    return None if text is None else "".join(str(text).split())


def uncite(text):
    """`text` with every \\cite's key list emptied (\\cite{A,B} -> \\cite{}): a \\cite's
    key list does not count when an anchor or a claim is compared (None stays None)."""
    if text is None:
        return None
    return CITE.sub(lambda m: m.group(0)[:m.start(1) - m.start()] + m.group(0)[m.end(1) - m.start():], text)


def _pattern(phrase, loose_space):
    """A regex of `phrase` in which each \\cite matches the same command (its [..]
    options too) with any key list; loose_space: each whitespace run matches any
    whitespace run, else everything else is verbatim."""
    def lit(s):
        if not loose_space:
            return re.escape(s)
        return "".join(r"\s+" if p.isspace() else re.escape(p) for p in re.split(r"(\s+)", s) if p)
    out, at = [], 0
    for m in CITE.finditer(phrase):
        out += [lit(phrase[at:m.start(1)]), r"[^}]*"]
        at = m.end(1)
    out.append(lit(phrase[at:]))
    return re.compile("".join(out))


def restate(mark):
    """The state of one editor icon drawn from the server's places, in the editor's
    unsaved text. `mark`: {"key", "key_index", "cite": [its \\cite's text when drawn,
    now], "claims": [[a claim span's text when drawn, now (None: all deleted)]] (a
    record's claim_spans; none for an unchecked item)}, compared with whitespace removed:
      its key gone from the \\cite's key list and another key at key_index (or none):
        "placeholder" for a placeholder key, else "unchecked" (the new key); its key
        still in the list (another key removed or added) keeps it;
      else a claim whose spans all read otherwise, \\cite key lists aside (uncite):
        "unchecked", previous (the record);
      else None: as drawn.
    -> {"state", "key", "previous", "key_index" (the shown key's place in the \\cite's
    key list now: moves when a key before it is removed or added)}"""
    key = str(mark.get("key") or "")
    index = int(mark.get("key_index") or 0)
    was, now = mark["cite"]
    if squeeze(now) != squeeze(was):
        m = CITE.fullmatch(now or "")
        keys = _keys(m) if m else []
        new = key if key in keys else (keys[index] if index < len(keys) else None)
        if new != key:
            return {"state": "placeholder" if new and is_placeholder(new) else "unchecked", "key": new or key,
                    "previous": False, "key_index": index}
        index = keys.index(key)
    claims = mark.get("claims") or []
    if claims and not any(b is not None and squeeze(uncite(a)) == squeeze(uncite(b)) for a, b in claims):
        return {"state": "unchecked", "key": key, "previous": True, "key_index": index}
    return {"state": None, "key": key, "previous": False, "key_index": index}


def unsaved(name, text, marks):
    """What the editor shows for its unsaved `text` of file `name`: each drawn icon's
    state (restate, in the order of `marks`) and every live citation of the skill's
    commands in it, one per key (detect; .tex files only, as unchecked_editor), where
    the server would put its icon. -> {"marks": [restate], "cites": [{"line" (1-based),
    "from", "ch", "key_index", "key", "state" placeholder | unchecked}]}"""
    cites = [{"line": d["line"], "from": d["from"], "ch": d["ch"], "key_index": d["cite"]["key_index"], "key": d["key"],
              "state": "placeholder" if is_placeholder(d["key"]) else "unchecked"}
             for d in (detect(text) if name.endswith(".tex") else [])]
    return {"marks": [restate(m) for m in marks], "cites": cites}


def find_file(roots):
    """The first `<root>/cited_papers/grounding.json` that exists, or None."""
    for root in roots:
        if root:
            path = os.path.join(root, FILE)
            if os.path.isfile(path):
                return path
    return None


def _source_name(name, files, project_root, latex_root):
    """A record's file (relative to the project root, or to the LaTeX root) ->
    the path among the bundle's sources, or None."""
    if name in files:
        return name
    if project_root and latex_root:
        rel = os.path.relpath(os.path.normpath(os.path.join(project_root, name)), os.path.normpath(latex_root))
        rel = rel.replace(os.sep, "/")
        if not rel.startswith("..") and rel in files:
            return rel
    return None


def _paragraph(lines, line):
    """The paragraph (blank-line delimited) holding 1-based `line` -> (its text, the
    0-based index of its first line)."""
    lo = hi = line - 1
    while lo > 0 and lines[lo - 1].strip():
        lo -= 1
    while hi + 1 < len(lines) and lines[hi + 1].strip():
        hi += 1
    return "\n".join(lines[lo:hi + 1]), lo


def _claim_spans(lines, line, claim):
    """Every place of `claim` in the paragraph holding 1-based `line`, whitespace runs
    matching any whitespace run (the claim is in the paragraph with whitespace collapsed)
    and each \\cite in it matching that command with any key list: [[start, end]],
    each {"line" (1-based), "ch" (UTF-16 units, the editor's columns)}. The record's
    claim is unchanged while one of them is; none: the claim changed."""
    words = str(claim or "").split()
    if not words:
        return []
    pattern = _pattern(" ".join(words), True)
    text, lo = _paragraph(lines, line)
    starts, at = [], 0
    for row in text.split("\n"):
        starts.append(at)
        at += len(row) + 1

    def pos(offset):
        row = max(i for i, s in enumerate(starts) if s <= offset)
        return {"line": lo + row + 1, "ch": len(text[starts[row]:offset].encode("utf-16-le")) // 2}
    return [[pos(m.start()), pos(m.end())] for m in pattern.finditer(text)]


def _keys(match):
    return [k.strip() for k in match.group(1).split(",") if k.strip()]


def live_cites(text):
    """_live_cites(text): scanned once for each text (many records of a file are placed
    in it), each caller its own copy."""
    return [dict(c, keys=list(c["keys"])) for c in _live_cites(text)]


@functools.lru_cache(maxsize=64)
def _live_cites(text):
    """Every \\cite command of `text` that is not in a comment or a verbatim-like
    environment (as citemarks.py marks them). -> [{"start", "end", "line" (1-based),
    "from", "ch" (UTF-16 units into the line, where the command starts and ends:
    the editor's columns),
    "nth" (the index among CITE's matches on the line, commented ones too, as
    citemarks.py counts), "count", "keys"}]"""
    from .citemarks import VERBATIM, _code_end   # citemarks imports CITE from here
    out, in_verbatim, offset = [], False, 0
    for number, line in enumerate(text.split("\n"), 1):
        code_end = _code_end(line)
        found = list(CITE.finditer(line))
        scanned = 0
        for nth, m in enumerate(found):
            for v in VERBATIM.finditer(line[:min(m.start(), code_end)], scanned):
                in_verbatim = v.group(1) == "begin"
            scanned = max(scanned, min(m.start(), code_end))
            if in_verbatim or m.start() >= code_end:
                continue
            out.append({"start": offset + m.start(), "end": offset + m.end(), "line": number,
                        "from": len(line[:m.start()].encode("utf-16-le")) // 2,
                        "ch": len(line[:m.end()].encode("utf-16-le")) // 2,
                        "nth": nth, "count": len(found), "keys": _keys(m)})
        for v in VERBATIM.finditer(line[:code_end], scanned):
            in_verbatim = v.group(1) == "begin"
        offset += len(line) + 1
    return out


# which text a placement is against: its name in the rule c reasons
TEXTS = {"build": "the build's source", "disk": "the file on disk"}


class Marks(follow.Followed):
    """Where each record's anchor is, kept in <data>/review/<project>/grounding-marks.json
    (follow.Followed): found by one search of the anchor (_pattern, as rule a reads it), then
    followed through the edit journal, so a reworded sentence keeps its mark. Keyed by mark_key,
    with "@disk" for the editor's side (the file on disk), which is followed on its own."""

    NAME = "grounding-marks.json"

    def place(self, record, name, text, against):
        """follow() the record's anchor in `text` (the file `name`) -> (start, end), ("lost", why),
        or None: no stored position (the first search did not find it once). The file on disk is
        reconciled with the journal first (Journal.reconcile), so an unseen write is mapped too."""
        key = mark_key(record) + ("@disk" if against == "disk" else "")
        words = record.get("anchor") or ""
        old = self.records.get(key)
        if against == "disk":   # also keeps the text as a blob, the base of the next reconcile
            same = old and old.get("anchor") == words and old.get("file") == name
            self.journal.reconcile(name, text, base=old["base"] if same else None)
        found = self.follow(key, name, words, text, lambda t: _cited_spans(record, t),
                            reconcile=against == "disk")
        if found[0] == "lost" and key not in self.records:
            return None
        return found


def _cited_spans(record, text):
    """The first placement of a mark: the anchor's spans (_pattern), none unless it occurs exactly
    once with exactly one live \\cite of the key starting inside (rule a); else rule b still applies."""
    spans = [m.span() for m in _pattern(record.get("anchor") or "", False).finditer(text)]
    if len(spans) != 1:
        return spans
    at, end = spans[0]
    inside = [c for c in live_cites(text) if at <= c["start"] < end and record.get("key") in c["keys"]]
    return spans if len(inside) == 1 else []


def mark_key(record):
    """A record's key in Marks: its id, else its citation key and claim."""
    return str(record.get("id") or "{}#{}".format(record.get("key"), record.get("claim_sha256") or record.get("claim")))


def find_cite(record, text, against="build", marks=None, name=None):
    """The exact \\cite of `record` in `text` (a file's text, or None), by these
    rules and nothing else (docs/grounding-format.md, Placement):
      a  the record's anchor occurs exactly once (verbatim, each \\cite in it read
         with any key list: _pattern) and exactly one live
         \\cite starting inside it holds the key: that \\cite; stale only if the
         claim is no longer in the paragraph;
      b  else exactly one live \\cite in the file holds the key: that \\cite,
         stale (the sentence changed since the check);
      c  else no position.
    `against` ("build": the bundle's copy of the sources, or "disk": the file on
    disk) names the text in the rule c reasons.
    With `marks` (a Marks; `name` the file's name among the sources) the anchor is searched only
    until it has a stored position; after that rule a reads the anchor's followed range, and rule b
    is not tried: a \\cite no longer in the range, or a range deleted, is rule c.
    -> {"rule", "line", "from", "ch", "cite": {nth, count, key_index, keys},
        "anchor_status", "stale", "stale_reason"}; rule c has line, from, ch and cite
        None."""
    key = str(record.get("key") or "")
    where = TEXTS[against]
    if text is None:
        return {"rule": "c", "line": None, "from": None, "ch": None, "cite": None, "anchor_status": "no file",
                "stale": True, "stale_reason": "the file is not among the build's sources" if against == "build"
                else "the file is not on disk"}
    cites = live_cites(text)
    words = record.get("anchor") or ""
    stored = marks.place(record, name or record.get("file"), text, against) \
        if marks is not None and words.strip() else None
    if stored is not None:
        hits = [] if stored[0] == "lost" else [stored]
    else:
        hits = [m.span() for m in _pattern(words, False).finditer(text)] if words.strip() else []
    if len(hits) == 1:
        at, end = hits[0]
        inside = [c for c in cites if at <= c["start"] < end and key in c["keys"]]
        if len(inside) == 1:
            c = inside[0]
            out = _placed("a", c, key)
            out["anchor_status"] = "found" if c["line"] == int(record.get("line") or 0) else "moved"
            if str(record.get("claim") or "").split():
                out["claim_spans"] = _claim_spans(text.split("\n"), c["line"], record.get("claim"))
                if not out["claim_spans"]:
                    out.update(stale=True, stale_reason="claim changed since the check")
            return out
    status = "ambiguous" if len(hits) > 1 else "no cite in anchor" if hits else "not found"
    if stored is not None:   # a followed position: never searched again
        why = "the citation is no longer in its sentence" if hits else "the cited sentence was {}".format(
            "deleted" if stored[1] == "deleted" else "changed by edits the desk did not record")
        return {"rule": "c", "line": None, "from": None, "ch": None, "cite": None,
                "anchor_status": status if hits else stored[1], "stale": True, "stale_reason": why}
    holding = [c for c in cites if key in c["keys"]]
    if len(holding) == 1:
        out = _placed("b", holding[0], key)
        out.update(anchor_status=status, stale=True, stale_reason="the sentence changed since the check")
        return out
    reason = ("the citation is not in {}".format(where) if not holding else
              "the key is cited {} times in {}; the record cannot be placed".format(len(holding), where))
    return {"rule": "c", "line": None, "from": None, "ch": None, "cite": None, "anchor_status": status,
            "stale": True, "stale_reason": reason}


def _placed(rule, c, key):
    return {"rule": rule, "line": c["line"], "from": c["from"], "ch": c["ch"], "anchor_status": None, "stale": False,
            "stale_reason": None, "cite": {"nth": c["nth"], "count": c["count"],
                                           "key_index": c["keys"].index(key), "keys": c["keys"]}}


def locate(record, text, marks=None, name=None):
    """Place one record in `text` (the file's text, or None) -> the fields to add:
    find_cite's, without `from` and `ch` and with `cite` only when placed."""
    out = find_cite(record, text, marks=marks, name=name)
    out.pop("from")
    out.pop("ch")
    out.pop("claim_spans", None)
    if out["cite"] is None:
        out.pop("cite")
    return out


def editor_place(record, text, sha, marks=None):
    """Where the editor draws `record`'s icon in `text`, the file as it is on disk
    now (blob id `sha`): {"sha", "rule", "line" (1-based), "from", "ch", "key_index" (the
    key's place in the \\cite's key list), "claim_spans"
    (rule a: _claim_spans, where the claim stands; the page tells while the text is
    edited whether it still does), "stale", "stale_reason"}, line and ch None for rule c. The page draws it only while its
    copy of the file is exactly that blob."""
    out = find_cite(record, text, "disk", marks, record.get("file"))
    return {"sha": sha, "rule": out["rule"], "line": out["line"], "from": out["from"], "ch": out["ch"],
            "key_index": out["cite"]["key_index"] if out["cite"] else None,
            "claim_spans": out.get("claim_spans", []), "stale": out["stale"], "stale_reason": out["stale_reason"]}


def pdf_reason(c, editor):
    """The PDF side's stale_reason of record `c` (placed in the build's source:
    rule, stale_reason) given its `editor` place (in the file on disk). A record
    the build's source cannot place but the file on disk can: the PDF was built
    before that text. Not placed in either: the citation is no longer in the file."""
    if c.get("rule") != "c" or not editor:
        return c.get("stale_reason")
    if editor.get("rule") != "c":
        if c.get("stale_reason") == "the citation is not in " + TEXTS["build"]:
            return "Not in the current PDF: it was built before this citation was added. Rebuild to place it."
        return "Not placed in the current PDF: it was built before the text on disk. Rebuild to place it."
    if c.get("stale_reason") == "the citation is not in " + TEXTS["build"] and \
            editor.get("stale_reason") == "the citation is not in " + TEXTS["disk"]:
        return "the citation is no longer in the file: neither in the build's source nor on disk"
    return c.get("stale_reason")


def load(path, files, read_source, project_root=None, latex_root=None, marks=None, read_editor=None,
         followed=None):
    """Read grounding.json at `path` (None or missing: empty) and place every
    record in the sources: `read_source(name)` -> text or None. `marks` (the
    bundle's citemarks.json) gives each record `at`: where its \\cite is typeset.
    `read_editor(name)` -> (text, blob sha) or None: the file as the editor shows
    it (the server: on disk now), each record's `editor` placed in it; default
    the sources' text. `followed` (a Marks): the anchors are followed through the edit journal
    (find_cite); the caller saves it."""
    on_disk = read_editor is not None   # else the editor's place is the sources' own: no PDF-side rewording
    if read_editor is None:
        def read_editor(name):
            text = read_source(name)
            return None if text is None else (text, repo.blob_sha(text.encode("utf-8")))
    if not path or not os.path.isfile(path):
        return empty()
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except ValueError as error:
        raise GroundingError("{}: {}".format(path, error))
    if not isinstance(data, dict):
        raise GroundingError("{}: not a JSON object".format(path))
    files = set(files)
    where = citemarks_index(marks)
    out = empty()
    out["path"] = path
    out["papers"] = data.get("papers") if isinstance(data.get("papers"), dict) else {}
    for record in data.get("citations") or []:
        if not isinstance(record, dict) or not record.get("file") or not record.get("key"):
            continue
        item = {k: record[k] for k in FIELDS if record.get(k) is not None}
        if item.get("verdict") not in VERDICTS:
            item["verdict"] = "unavailable"
        paper = out["papers"].get(item["key"])
        status = paper.get("status") if isinstance(paper, dict) else None
        if status:
            item["paper_status"] = status
        if status in ("missing", "mismatch"):   # no copy, or a downloaded PDF that is not the cited work
            item["verdict"] = "unavailable"
        item["anchor"] = record.get("anchor") or ""
        name = _source_name(str(record["file"]), files, project_root, latex_root)
        item["file"] = name or str(record["file"])
        item.update(locate(record, read_source(name) if name else None, followed, name))
        item["at"] = [{k: m[k] for k in ("page", "x", "y", "size")}
                      for m in where.get((item["file"], item["line"], item["cite"]["nth"]), [])] if item.get("cite") else []
        shown = read_editor(name) if name else None
        item["editor"] = editor_place(dict(record, file=item["file"]), shown[0], shown[1],
                                      followed if on_disk else None) if shown else editor_place(record, None, None)
        if on_disk:
            item["stale_reason"] = pdf_reason(item, item["editor"])
        out["citations"].append(item)
    return out


BIB_ENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s{}]+)\s*,")
BIB_TITLE = re.compile(r'(?:^|[,\s])title\s*=\s*([{"])', re.I)


def bib_titles(files, read_source):
    """{key: title} of every entry of the .bib files among `files` (the first file
    that has the key wins), its TeX markup stripped (bib.plain)."""
    out = {}
    for name in sorted(f for f in files if f.endswith(".bib")):
        text = read_source(name) or ""
        for m in BIB_ENTRY.finditer(text):
            if m.group(1).lower() in ("string", "comment", "preamble") or m.group(2) in out:
                continue
            body = bib_mod._group(text, m.end(1) + text[m.end(1):m.end()].index("{"))[0]
            t = BIB_TITLE.search(body)
            if not t:
                continue
            if t.group(1) == "{":
                raw = bib_mod._group(body, t.end() - 1)[0]
            else:
                end = body.find('"', t.end())
                raw = body[t.end():end if end >= 0 else len(body)]
            title = bib_mod.plain(raw)
            if title:
                out[m.group(2)] = title
    return out


def citemarks_index(marks):
    """citemarks.json -> {(file, line, nth): [mark]} (see citemarks.py)."""
    out = {}
    for m in (marks or {}).get("marks", []):
        out.setdefault((m.get("file"), m.get("line"), m.get("nth")), []).append(m)
    return out


def count(data):
    cites = data.get("citations", [])
    return {"citations": len(cites), "stale": sum(1 for c in cites if c.get("stale"))}


def _git_top(directory):
    import subprocess
    proc = subprocess.run(["git", "-C", directory, "rev-parse", "--show-toplevel"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return proc.stdout.decode().strip() if proc.returncode == 0 else None


def roots(project):
    """Where the project's cited_papers/ may be, in order: the writing root,
    the LaTeX root's git top level and the LaTeX root."""
    latex_root = project["latex_root"]
    return [project.get("writing_root"), _git_top(latex_root) if os.path.isdir(latex_root) else None, latex_root]


def place(path, project, files, read_source, marks=None, read_editor=None, followed=None):
    """load() the records at `path` (the project's grounding.json, or None)
    with its project root, and the bundle's unchecked citations (unchecked_pdf).
    Raises GroundingError on a broken file."""
    data = empty() if not path else load(
        path, files, read_source, project_root=os.path.dirname(os.path.dirname(path)),
        latex_root=project["latex_root"], marks=marks, read_editor=read_editor, followed=followed)
    data["unchecked"] = {"pdf": unchecked_pdf(data, files, read_source, marks), "editor": []}
    data["titles"] = bib_titles(files, read_source)
    return data


def read(project, files, read_source, say=lambda text: None, marks=None, followed=None):
    """The project's grounding records for the bundle. The project root is the
    first of roots(project) that has cited_papers/grounding.json. A broken
    file is a warning."""
    path = find_file(roots(project))
    try:
        data = place(path, project, files, read_source, marks, followed=followed)
    except GroundingError as error:
        say("warning: grounding records skipped: {}".format(error))
        data = empty()
        data["unchecked"] = {"pdf": unchecked_pdf(data, files, read_source, marks), "editor": []}
        return data
    n = count(data)
    if path:
        say("grounding: {} citation records, {} stale, {} without a typeset position".format(
            n["citations"], n["stale"], sum(1 for c in data["citations"] if not c.get("at"))))
    return data
