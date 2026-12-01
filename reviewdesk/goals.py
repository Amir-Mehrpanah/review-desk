"""Read the writing workflows' goal trees into a JSON-able listing.

A writing workflow keeps one goal tree per document at
`<writing root>/writing/<doc>/tree.json` (see
~/.claude/skills/orchestrator/workflows/README.md): `context`, `root` (nested
nodes with `children`), `revisions` and a per-unit `ledger`. `publish` reads
every such file (read only; the project is never written) and puts this into
the bundle as goals.json:

    {"docs": [{"doc", "path", "context", "roots": [id], "nodes": {id: node}}]}

A node keeps the fields the page shows (id, unit, position, role, shape,
heading, goal, takeaway, requests, status, function, builds_on, prepares, narrative,
file, angle) plus `parent`, `children` (ids), `rounds` and `source`:

- `rounds`: the angle rounds, oldest first, each {round, kind, base,
  feedback, angles}. Taken from `angle_rounds` (the planner schema) or, for
  trees written by the engine, from the flat `angles` list grouped by its
  `round_no` (or by runs of the same `round`); angles in a round are sorted
  by `rank` (or keep their order, best first).
- `source`: where its text is in the bundle's sources: {file, line, text}
  where line is the line of the marker `% wf:<doc>:<node>`, and text says
  whether text follows the marker; or, for a revised paragraph without a
  marker, the line of the paragraph that starts with its `anchor`. None when
  the node has no place in the sources yet.
- `planned`: only when `source` is None, where the text will go: {file, line,
  how}. The file is the node's own `file` or its nearest ancestor's; the line
  is the end of the paragraph its `after` anchor starts (how "after"), else
  the parent's `heading` (how "heading"), else the end of the file (how
  "end"); line is None when the file is not among the sources (how
  "missing"). None when no file is known.

The ledger and the snapshots are left out: the page does not show them.
"""
import json
import os
import re

from . import headings

MARKER = re.compile(r"^[ \t]*%[ \t]*wf:([\w.-]+):([\w.-]+)[ \t]*$")
NODE_FIELDS = ("unit", "position", "role", "shape", "heading", "goal", "goal_source", "takeaway", "status",
               "function", "builds_on", "prepares", "narrative", "file", "anchor", "after", "math", "angle", "genre",
               "requests")   # requests: what the user asked for (a revision node), beside the goal (takeaway)
# a node's status values (docs/store.md of the writing workflows); the page can set them (statusedit.py)
STATUSES = ("goal-set", "angles-proposed", "variants-requested", "angle-chosen", "plan-checked", "decomposed",
            "scaffolded", "written", "done", "cap", "replan", "scaffold-failed", "critic-failed", "check-failed")
ANGLE_FIELDS = ("id", "round", "label", "axis", "summary", "foregrounds", "gives_up", "rank", "serves_takeaway",
                "variant_of", "change_applied", "desk_id")


def find_trees(writing_root):
    """-> [(doc, path)] for every writing/<doc>/tree.json, sorted by doc."""
    base = os.path.join(writing_root or "", "writing")
    out = []
    if not writing_root or not os.path.isdir(base):
        return out
    for doc in sorted(os.listdir(base)):
        path = os.path.join(base, doc, "tree.json")
        if not doc.startswith(".") and os.path.isfile(path):
            out.append((doc, path))
    return out


def find_markers(files, read_file):
    """-> {(doc, node): {file, line, text}} from the marker lines in the sources."""
    found = {}
    for name in files:
        if not name.endswith(".tex"):
            continue
        text = read_file(name)
        if not text or "wf:" not in text:
            continue
        lines = text.split("\n")
        for i, line in enumerate(lines):
            match = MARKER.match(line)
            if not match:
                continue
            following = lines[i + 1] if i + 1 < len(lines) else ""
            has_text = bool(following.strip()) and not MARKER.match(following)
            found.setdefault((match.group(1), match.group(2)),
                             {"file": name, "line": i + 1, "text": has_text})
    return found


def _rounds(node):
    if isinstance(node.get("angle_rounds"), list):
        rounds = []
        for r in node["angle_rounds"]:
            if not isinstance(r, dict):
                continue
            angles = [_angle(a) for a in r.get("angles") or [] if isinstance(a, dict)]
            rounds.append({"round": r.get("round"), "kind": r.get("kind"), "base": r.get("base"),
                           "feedback": r.get("feedback"), "angles": _ranked(angles)})
        return rounds
    angles = [a for a in node.get("angles") or [] if isinstance(a, dict)]
    rounds = []
    for a in angles:
        key = a.get("round_no", a.get("round"))
        if not rounds or rounds[-1]["_key"] != key:
            kind = "variants" if a.get("round") in ("variant", "variants") else "explore"
            rounds.append({"_key": key, "round": len(rounds) + 1, "kind": kind, "base": a.get("variant_of"),
                           "feedback": a.get("change_applied"), "angles": []})
        rounds[-1]["angles"].append(_angle(a))
    for r in rounds:
        del r["_key"]
        r["angles"] = _ranked(r["angles"])
        for i, a in enumerate(r["angles"]):
            a["round"] = r["round"]
            a.setdefault("rank", i + 1)
    return rounds


def _angle(a):
    out = {k: a[k] for k in ANGLE_FIELDS if a.get(k) is not None}
    if isinstance(a.get("round_no"), int):
        out["round"] = a["round_no"]
    return out


def _ranked(angles):
    return sorted(angles, key=lambda a: a["rank"] if isinstance(a.get("rank"), int) else 1000)


def _rel(path, writing_root, latex_root):
    """A path relative to the writing root -> relative to the LaTeX root, or None."""
    if not path or not writing_root or not latex_root:
        return path
    full = os.path.normpath(os.path.join(writing_root, path))
    rel = os.path.relpath(full, os.path.normpath(latex_root))
    return None if rel.startswith("..") else rel


def _anchor_line(text, anchor):
    words = " ".join(str(anchor).split())
    if not text or not words:
        return None
    for i, line in enumerate(text.split("\n")):
        if " ".join(line.split()).startswith(words[:60]):
            return i + 1
    return None


def _paragraph_end(text, start):
    """The last line (1-based) of the paragraph that starts on line `start`."""
    lines = text.split("\n")
    end = start
    while end < len(lines) and lines[end].strip():
        end += 1
    return end


def _heading_line(text, heading):
    """The line of the heading (\\chapter ... \\paragraph, title or short title)
    that reads `heading`, compared as headings.normalise does; else None."""
    key = headings.normalise(heading)
    for event in headings.scan(text) if key else ():
        if event[0] == "heading" and key in (headings.normalise(event[4]), headings.normalise(event[5] or "")):
            return event[1]
    return None


def _planned(node, parent, file_raw, read_file, writing_root, latex_root):
    """Where a node without text in the sources will go (see the module docstring)."""
    name = _rel(file_raw, writing_root, latex_root) if file_raw else None
    if not name:
        return None
    text = read_file(name)
    if text is None:
        return {"file": name, "line": None, "how": "missing"}
    if node.get("after"):
        start = _anchor_line(text, node["after"])
        if start:
            return {"file": name, "line": _paragraph_end(text, start), "how": "after"}
    if parent and parent.get("heading"):
        line = _heading_line(text, parent["heading"])
        if line:
            return {"file": name, "line": line, "how": "heading"}
    count = len(text.split("\n")) - (1 if text.endswith("\n") else 0)
    return {"file": name, "line": max(1, count), "how": "end"}


def load_tree(doc, path, markers, read_file, writing_root=None, latex_root=None):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    nodes, roots = {}, []

    def visit(node, parent, inherited_file=None):
        if not isinstance(node, dict) or not node.get("id"):
            return
        node_id = str(node["id"])
        file_raw = node.get("file") or inherited_file
        out = {k: node[k] for k in NODE_FIELDS if node.get(k) is not None}
        if "requests" in out:   # requests: a list of strings (one string is taken as a list of one)
            raw = out["requests"] if isinstance(out["requests"], list) else [out["requests"]]
            out["requests"] = [str(r) for r in raw if isinstance(r, (str, int, float)) and str(r).strip()]
        out.update({"id": node_id, "parent": parent, "children": [], "rounds": _rounds(node), "source": None,
                    "planned": None})
        if (doc, node_id) in markers:
            out["source"] = dict(markers[(doc, node_id)])
        elif node.get("file") and node.get("anchor"):
            name = _rel(node["file"], writing_root, latex_root)
            line = _anchor_line(read_file(name), node["anchor"]) if name else None
            if line:
                out["source"] = {"file": name, "line": line, "text": True}
        if out["source"] is None:
            out["planned"] = _planned(node, nodes.get(parent), file_raw, read_file, writing_root, latex_root)
        nodes[node_id] = out
        if parent is None:
            roots.append(node_id)
        else:
            nodes[parent]["children"].append(node_id)
        for child in node.get("children") or []:
            visit(child, node_id, file_raw)

    visit(data.get("root"), None)
    for revision in (data.get("revisions") or {}).values():
        visit(revision, None)
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    return {"doc": doc, "path": path, "context": context, "roots": roots, "nodes": nodes}


def load(writing_root, files, read_file, latex_root=None):
    """-> {"docs": [...], "errors": [...]} for every goal tree under writing_root."""
    trees = find_trees(writing_root)
    markers = find_markers(files, read_file) if trees else {}
    docs, errors = [], []
    for doc, path in trees:
        try:
            docs.append(load_tree(doc, path, markers, read_file, writing_root, latex_root))
        except (OSError, ValueError) as error:
            errors.append("{}: {}".format(path, error))
    return {"docs": docs, "errors": errors}


def count(goals):
    return {"docs": len(goals["docs"]), "nodes": sum(len(d["nodes"]) for d in goals["docs"])}


def unit(doc, node):
    """The review desk's unit key for a goal-tree node."""
    return "goal:{}:{}".format(doc, node)
