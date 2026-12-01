"""Read a plan directory (markdown files with front matter) into a JSON-able tree.

A plan file starts with a block between two `---` lines holding `key: value`
lines (plan, parent, status, order, title, note, ...). Block lists under a key
(`key:` followed by indented `- item` lines) are kept as lists. The hierarchy
comes from `parent:`; a file without one falls back to the longest other id
that is a prefix of its own id up to a dash (`02-kappa-c2` under `02-kappa`).

A node may name its source with a line such as
    **Source:** `chapters/background/attribution.tex`, label `sec:background-attribution`
"""
import os
import re

from . import headings

_ITEM = re.compile(r"^[ \t]+-[ \t]+(.*)$")
_SOURCE = re.compile(r"^\*\*Source:\*\*(.*)$", re.M)
_TICK = re.compile(r"`([^`]+)`")
_SOURCE_EXT = (".tex", ".bib", ".sty", ".cls", ".md", ".txt")


def _unquote(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1]
    return text


def split_front_matter(text):
    """-> (fields dict, body). No front matter: ({}, text)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    fields, listing = {}, None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() == "---":
            return fields, "\n".join(lines[i + 1:]).lstrip("\n")
        if listing is not None:
            item = _ITEM.match(line)
            if item:
                fields[listing].append(_unquote(item.group(1)))
                continue
            listing = None
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not key or line[:1] in " \t#":
            continue
        if value.strip():
            fields[key] = _unquote(value)
        else:
            fields[key] = []
            listing = key
    return {}, text


def parse_source(body):
    """The node's **Source:** line -> {"file", "label"} or None."""
    match = _SOURCE.search(body)
    if not match:
        return None
    file_name, label = None, None
    for tick in _TICK.findall(match.group(1)):
        if file_name is None and tick.endswith(_SOURCE_EXT) and " " not in tick:
            file_name = tick
        elif label is None and re.fullmatch(r"[A-Za-z]+:[\w:.-]+", tick):
            label = tick
    if not file_name:
        return None
    return {"file": file_name, "label": label}


def _order_key(node):
    try:
        order = float(node.get("order", ""))
    except (TypeError, ValueError):
        order = float("inf")
    return (order, node["id"])


def load(plan_dir):
    """-> {"roots": [id...], "nodes": {id: node}}; node has id, parent, children,
    status, title, note, order, source, body, file."""
    nodes = {}
    for name in sorted(os.listdir(plan_dir)):
        path = os.path.join(plan_dir, name)
        if not name.endswith(".md") or name.startswith(".") or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as handle:
            fields, body = split_front_matter(handle.read())
        if not fields and not re.match(r"^\d", name):
            continue
        node_id = str(fields.get("plan") or name[:-3])
        nodes[node_id] = {
            "id": node_id,
            "parent": fields.get("parent") or None,
            "status": fields.get("status") or "",
            "title": fields.get("title") or node_id,
            "note": fields.get("note") or "",
            "order": fields.get("order") or "",
            "source": parse_source(body),
            "body": body,
            "file": name,
            "children": [],
        }
    ids = sorted(nodes, key=len, reverse=True)
    for node in nodes.values():
        if isinstance(node["parent"], list):
            node["parent"] = None
        if node["parent"] not in nodes:
            explicit = node["parent"]
            node["parent"] = None
            if explicit is None:
                for other in ids:
                    if other != node["id"] and node["id"].startswith(other + "-"):
                        node["parent"] = other
                        break
    roots = []
    for node in sorted(nodes.values(), key=_order_key):
        if node["parent"]:
            nodes[node["parent"]]["children"].append(node["id"])
        else:
            roots.append(node["id"])
    # A lone "00-..." root adopts the other parentless nodes, so one tree shows.
    if len(roots) > 1:
        tops = [r for r in roots if r.startswith("00-")]
        if len(tops) == 1:
            top = tops[0]
            for other in roots:
                if other != top:
                    nodes[other]["parent"] = top
                    nodes[top]["children"].append(other)
            roots = [top]
    return {"roots": roots, "nodes": nodes}


def resolve_sources(tree, read_file, files=None, main=None):
    """Give every node a place in the sources, in node["source"].

    `read_file(path)` returns the text or None (it should cache: files are
    asked for more than once); `files` lists the source
    files and `main` is the main file; both are optional. The place is
    found, in this order (source["how"]):

    - "label": the line of the node's `\\label{...}` in its **Source:** file;
    - "heading": the line of the `\\chapter` ... `\\paragraph` heading whose
      title is the node's title without its number (`heading_place`); a
      node with a Source file but no label found looks in that file first;
    - "file": line 1 of the node's Source file when neither is found
      (approximate);
    - "inherited": the place of the nearest ancestor that has one
      (approximate; source["from"] names the ancestor that was found by
      label, heading or file).

    A node with none of these keeps source None, or, when it names a file
    that is not among the sources, source["missing"] = True. A node placed
    elsewhere than its named file keeps that in source["declared"].
    """
    declared_files = [n["source"]["file"] for n in tree["nodes"].values() if n.get("source")]
    index = None

    def get_index():
        nonlocal index
        if index is None:
            index = headings.Index(list(files or []) + declared_files, read_file, main)
        return index

    nodes = tree["nodes"]
    for node_id in _top_down(tree):
        node = nodes[node_id]
        declared = node.get("source")
        place = None
        if declared:
            text = read_file(declared["file"])
            if text is not None and declared.get("label"):
                needle = "\\label{" + declared["label"] + "}"
                for number, line in enumerate(text.splitlines(), 1):
                    if needle in line:
                        place = dict(declared, line=number, how="label")
                        break
        if place is None:
            found = heading_place(node, nodes, get_index(),
                                  prefer_file=declared["file"] if declared and read_file(declared["file"]) is not None else None)
            if found:
                place = dict(found, how="heading")
        if place is None and declared and read_file(declared["file"]) is not None:
            place = dict(declared, line=1, how="file", approximate=True)
        if place is None:
            ancestor = _placed_ancestor(node, nodes)
            if ancestor:
                src = ancestor["source"]
                place = {"file": src["file"], "line": src["line"], "how": "inherited", "approximate": True,
                         "from": src.get("from") or ancestor["id"]}
        if place is not None:
            if declared and (place["file"] != declared["file"] or place["how"] == "inherited"):
                place["declared"] = {"file": declared["file"], "label": declared.get("label")}
            place.setdefault("label", declared.get("label") if declared and place["file"] == declared["file"] else None)
            node["source"] = place
        elif declared:
            node["source"] = dict(declared, line=1, missing=True, how="missing")
    return tree


def _top_down(tree):
    """Node ids, every parent before its children."""
    out, seen = [], set()
    todo = list(tree["roots"])
    while todo:
        node_id = todo.pop(0)
        if node_id in seen or node_id not in tree["nodes"]:
            continue
        seen.add(node_id)
        out.append(node_id)
        todo.extend(tree["nodes"][node_id]["children"])
    out.extend(n for n in tree["nodes"] if n not in seen)
    return out


def _ancestors(node, nodes):
    seen = {node["id"]}
    parent = node.get("parent")
    while parent and parent in nodes and parent not in seen:
        seen.add(parent)
        yield nodes[parent]
        parent = nodes[parent].get("parent")


def _placed_ancestor(node, nodes):
    for ancestor in _ancestors(node, nodes):
        src = ancestor.get("source")
        if src and not src.get("missing") and src.get("line"):
            return ancestor
    return None


def _scopes(node, nodes, index, prefer_file):
    """Scopes to look in, nearest first: lists of headings. The node's own
    Source file; then for each placed ancestor, the headings inside its
    section (or, when it sits at the top of a file, inside that file and the
    files it inputs). None at the end means "anywhere": only when no
    ancestor has a place."""
    scopes = []
    if prefer_file:
        scopes.append(("file", index.in_files(index.closure(prefer_file))))
    any_placed = False
    for ancestor in _ancestors(node, nodes):
        src = ancestor.get("source")
        if not src or src.get("missing") or not src.get("line"):
            continue
        any_placed = True
        head = index.containing(src["file"], src["line"]) if src.get("how") != "file" else None
        if head is not None:
            scopes.append(("ancestor", index.extent(head)))
        else:
            scopes.append(("ancestor", index.in_files(index.closure(src["file"]))))
    if not any_placed:
        scopes.append(("anywhere", index.headings))
    return scopes


FUZZY = 0.6


def heading_place(node, nodes, index, prefer_file=None):
    """The heading that names this node, or None. -> {file, line, heading,
    level, match, candidates}.

    The node's title loses its number ("1.1 Motivation" -> "Motivation") and
    is compared, normalised, with each heading's title and short title: the
    whole title first (match "exact"), then the parts before " -- " or ": "
    on either side ("partial"), then, inside the nearest scope only, by
    shared content words ("fuzzy", Dice >= 0.6; never when the
    scope is the whole document). Scopes are tried nearest
    first (see `_scopes`). Ties go to document order.
    """
    keys = headings.title_keys(node.get("title"))
    if not keys:
        return None
    for depth, (where, scope) in enumerate(_scopes(node, nodes, index, prefer_file)):
        scope = [h for h in scope if h["level"] in headings.MATCHED]
        exact = [h for h in scope if keys[0] in h["keys"]]
        partial = [h for h in scope if any(k in h["keys"] or k in h["parts"] for k in keys)] if not exact else []
        group, how = (exact, "exact") if exact else (partial, "partial")
        scores = {}
        if not group and depth == 0 and where != "anywhere":
            for h in scope:
                best = max(headings.similarity(k, hk) for k in keys for hk in h["keys"] + h["parts"]) \
                    if h["keys"] else 0.0
                if best >= FUZZY:
                    scores[id(h)] = best
            group, how = [h for h in scope if id(h) in scores], "fuzzy"
        if not group:
            continue
        best = min(group, key=lambda h: (-scores.get(id(h), 0.0), h["order"]))
        out = {"file": best["file"], "line": best["line"], "heading": best["title"], "level": best["level"],
               "match": how}
        if len(group) > 1:
            out["candidates"] = len(group)
        return out
    return None

