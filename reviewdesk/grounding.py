"""Citation grounding records (docs/grounding-format.md) into the bundle.

The citation-grounding skill writes `<project root>/cited_papers/grounding.json`:
one record per (\\cite, key) with a verdict on whether the cited paper supports
the claim. `publish` (full and --plan-only) reads it, finds each record's
\\cite in the bundle's sources by find_cite's exact rules (the anchor verbatim
and exactly once; else the only live \\cite of the key; else nowhere: no
nearest line, no similar text, no other cite), and writes the result as
grounding.json:

    {"version": 1, "path", "papers": {...}, "citations": [record + {
        "file"            the path among the bundle's sources (or as given),
        "rule"            a | b | c (find_cite),
        "line"            the line of the \\cite, 1-based; None for rule c,
        "anchor_status"   found | moved | not found | ambiguous | no cite in anchor
                          | no file,
        "stale"           true when the claim no longer matches the text,
        "stale_reason"    why (claim changed, the sentence changed, ...),
        "editor"          the same rules against the file the editor shows
                          (editor_place): {sha, rule, line, ch, stale, stale_reason},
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
                          is not placed}]}

A missing file gives {"citations": []}; a broken one raises GroundingError.
"""
import json
import os
import re

from . import anchor as anchor_mod
from . import repo

FILE = os.path.join("cited_papers", "grounding.json")
VERDICTS = ("grounded", "partial", "ungrounded", "unavailable")
CITE = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}")
FIELDS = ("id", "key", "claim", "claim_sha256", "verdict", "quote", "page", "explanation", "checked",
          "accepted", "assessed")   # accepted, assessed: the user marked it supported (the check said `assessed`)


class GroundingError(Exception):
    pass


def empty():
    return {"version": 1, "path": None, "papers": {}, "citations": []}


def find_file(roots):
    """The first `<root>/cited_papers/grounding.json` that exists, or None."""
    for root in roots:
        if root:
            path = os.path.join(root, FILE)
            if os.path.isfile(path):
                return path
    return None


def _norm(text):
    return " ".join(str(text or "").split())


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
    """The text of the paragraph (blank-line delimited) holding 1-based `line`."""
    lo = hi = line - 1
    while lo > 0 and lines[lo - 1].strip():
        lo -= 1
    while hi + 1 < len(lines) and lines[hi + 1].strip():
        hi += 1
    return "\n".join(lines[lo:hi + 1])


def _keys(match):
    return [k.strip() for k in match.group(1).split(",") if k.strip()]


def live_cites(text):
    """Every \\cite command of `text` that is not in a comment or a verbatim-like
    environment (as citemarks.py marks them). -> [{"start", "end", "line" (1-based),
    "ch" (UTF-16 units into the line, where the command ends: the editor's column),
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
                        "ch": len(line[:m.end()].encode("utf-16-le")) // 2,
                        "nth": nth, "count": len(found), "keys": _keys(m)})
        for v in VERBATIM.finditer(line[:code_end], scanned):
            in_verbatim = v.group(1) == "begin"
        offset += len(line) + 1
    return out


def find_cite(record, text):
    """The exact \\cite of `record` in `text` (a file's text, or None), by these
    rules and nothing else (docs/grounding-format.md, Placement):
      a  the record's anchor occurs verbatim exactly once and exactly one live
         \\cite starting inside it holds the key: that \\cite; stale only if the
         claim is no longer in the paragraph;
      b  else exactly one live \\cite in the file holds the key: that \\cite,
         stale (the sentence changed since the check);
      c  else no position.
    -> {"rule", "line", "ch", "cite": {nth, count, key_index, keys}, "anchor_status",
        "stale", "stale_reason"}; rule c has line, ch and cite None."""
    key = str(record.get("key") or "")
    if text is None:
        return {"rule": "c", "line": None, "ch": None, "cite": None, "anchor_status": "no file",
                "stale": True, "stale_reason": "the file is not among the sources"}
    cites = live_cites(text)
    words = record.get("anchor") or ""
    hits = anchor_mod.occurrences(text, words)
    if len(hits) == 1:
        at = text.find(words)
        inside = [c for c in cites if at <= c["start"] < at + len(words) and key in c["keys"]]
        if len(inside) == 1:
            c = inside[0]
            out = _placed("a", c, key)
            out["anchor_status"] = "found" if c["line"] == int(record.get("line") or 0) else "moved"
            claim = _norm(record.get("claim"))
            if claim and claim not in _norm(_paragraph(text.split("\n"), c["line"])):
                out.update(stale=True, stale_reason="claim changed since the check")
            return out
    status = "ambiguous" if len(hits) > 1 else "no cite in anchor" if hits else "not found"
    holding = [c for c in cites if key in c["keys"]]
    if len(holding) == 1:
        out = _placed("b", holding[0], key)
        out.update(anchor_status=status, stale=True, stale_reason="the sentence changed since the check")
        return out
    reason = ("the citation is no longer in the file" if not holding else
              "the key is cited {} times; the record cannot be placed".format(len(holding)))
    return {"rule": "c", "line": None, "ch": None, "cite": None, "anchor_status": status,
            "stale": True, "stale_reason": reason}


def _placed(rule, c, key):
    return {"rule": rule, "line": c["line"], "ch": c["ch"], "anchor_status": None, "stale": False,
            "stale_reason": None, "cite": {"nth": c["nth"], "count": c["count"],
                                           "key_index": c["keys"].index(key), "keys": c["keys"]}}


def locate(record, text):
    """Place one record in `text` (the file's text, or None) -> the fields to add:
    find_cite's, without `ch` and with `cite` only when placed."""
    out = find_cite(record, text)
    out.pop("ch")
    if out["cite"] is None:
        out.pop("cite")
    return out


def editor_place(record, text, sha):
    """Where the editor draws `record`'s icon in `text`, the file as it is on disk
    now (blob id `sha`): {"sha", "rule", "line" (1-based), "ch", "stale",
    "stale_reason"}, line and ch None for rule c. The page draws it only while its
    copy of the file is exactly that blob."""
    out = find_cite(record, text)
    return {"sha": sha, "rule": out["rule"], "line": out["line"], "ch": out["ch"],
            "stale": out["stale"], "stale_reason": out["stale_reason"]}


def load(path, files, read_source, project_root=None, latex_root=None, marks=None, read_editor=None):
    """Read grounding.json at `path` (None or missing: empty) and place every
    record in the sources: `read_source(name)` -> text or None. `marks` (the
    bundle's citemarks.json) gives each record `at`: where its \\cite is typeset.
    `read_editor(name)` -> (text, blob sha) or None: the file as the editor shows
    it (the server: on disk now), each record's `editor` placed in it; default
    the sources' text."""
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
        item.update(locate(record, read_source(name) if name else None))
        item["at"] = [{k: m[k] for k in ("page", "x", "y", "size")}
                      for m in where.get((item["file"], item["line"], item["cite"]["nth"]), [])] if item.get("cite") else []
        shown = read_editor(name) if name else None
        item["editor"] = editor_place(record, shown[0], shown[1]) if shown else editor_place(record, None, None)
        out["citations"].append(item)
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


def place(path, project, files, read_source, marks=None, read_editor=None):
    """load() the records at `path` (the project's grounding.json, or None)
    with its project root. Raises GroundingError on a broken file."""
    if not path:
        return empty()
    return load(path, files, read_source, project_root=os.path.dirname(os.path.dirname(path)),
                latex_root=project["latex_root"], marks=marks, read_editor=read_editor)


def read(project, files, read_source, say=lambda text: None, marks=None):
    """The project's grounding records for the bundle. The project root is the
    first of roots(project) that has cited_papers/grounding.json. A broken
    file is a warning."""
    path = find_file(roots(project))
    if not path:
        return empty()
    try:
        data = place(path, project, files, read_source, marks)
    except GroundingError as error:
        say("warning: grounding records skipped: {}".format(error))
        return empty()
    n = count(data)
    say("grounding: {} citation records, {} stale, {} without a typeset position".format(
        n["citations"], n["stale"], sum(1 for c in data["citations"] if not c.get("at"))))
    return data
