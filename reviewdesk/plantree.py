"""Read a plan directory (markdown files with front matter) into a JSON-able tree.

A plan file starts with a block between two `---` lines holding `key: value`
lines (plan, parent, status, order, title, note, ...). Block lists under a key
(`key:` followed by indented `- item` lines) are kept as lists. The hierarchy
comes from `parent:`; a file without one falls back to the longest other id
that is a prefix of its own id up to a dash (`02-kappa-c2` under `02-kappa`).

A node may name its source with a line such as
    **Source:** `chapters/background/attribution.tex`, label `sec:background-attribution`
A paragraph's node is placed by a marker line `% plan: <node id>` directly above
the paragraph in the source (planmarks.py); `place: marker` in its front matter
says it has no other place, so a node whose marker is gone says so. Such nodes
come in the order of their markers in the file, not of `order:` (`_text_order`).
"""
import os
import re

from . import headings, planmarks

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


def stamp(plan_dir):
    """The name, mtime and size of every file the plan is read from (each `.md` and
    `.goal.json` of the plan dir), as one string: it changes when a plan file or a
    node's goal data is added, changed or deleted."""
    parts = []
    for name in sorted(os.listdir(plan_dir)):
        if name.endswith((".md", ".goal.json")) and not name.startswith("."):
            try:
                st = os.stat(os.path.join(plan_dir, name))
            except OSError:
                continue
            parts.append("{}:{}:{}".format(name, st.st_mtime_ns, st.st_size))
    return "\n".join(parts)


def load(plan_dir):
    """-> {"roots": [id...], "nodes": {id: node}}; node has id, parent, children,
    status, title, note, order, source, place, body, file."""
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
            "place": fields.get("place") if isinstance(fields.get("place"), str) else None,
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


def resolve_sources(tree, read_file, files=None, main=None, markers=None):
    """Give every node its place in the sources, in node["source"]. Nothing is
    searched for and no closest match is taken: a place is exact or there is none.

    `read_file(path)` returns the text or None (it should cache: files are
    asked for more than once); `files` lists the source files and `main` is
    the main file; both are optional (markers are looked for in `files` and the
    named files; `markers`, a planmarks.Markers of them, is made when not given).
    Siblings placed by markers are then put in text order (`_text_order`).
    The rules, in this order (source["how"]):

    - "label": the node's **Source:** names a file and a label, and
      `\\label{<label>}` occurs exactly once in that file: its line;
    - "marker": a marker line `% plan: <node id>` in the sources is directly
      above a paragraph's first line, and it is the only marker line with that
      id and the only marker above that paragraph: the paragraph, from its
      first line to the line before the next blank line (source["line"] ..
      source["end_line"]; source["marker_line"] is the marker's line); the id
      on several marker lines, a marker not directly above a paragraph or two
      markers above one paragraph is no place (source["conflict"]); a node
      with `place: marker` and no marker line is no place, "marker removed"
      (source["removed"]);
    - "heading": the node's title without its number is the title of exactly
      one `\\chapter` ... `\\paragraph` heading in its scope (`heading_place`);
    - "inherited": a node that names no Source and whose title is the title
      of no heading in its scope shows its parent's place, as a rule, not a
      guess: source["from"] is the parent, source["reason"] why the node has
      no place of its own.

    Otherwise the node has no place: source = {"how": "none", "missing": True,
    "reason", "file", "label"} (the file and label it names, else None): a
    named file that is not among the sources, a label that does not occur
    exactly once, a marker that does not place it (above), a named file
    without a label in which no heading has the
    node's title, a title shared by several headings in the scope, or no
    place of its own and a parent without one.
    """
    declared_files = [n["source"]["file"] for n in tree["nodes"].values() if n.get("source")]
    index = None

    def get_index():
        nonlocal index
        if index is None:
            index = headings.Index(list(files or []) + declared_files, read_file, main)
            # the document: the headings reached from the main file; without one, all the sources
            index.document = (([h for h in index.headings if h["reached"]], "the document")
                              if main and read_file(main) is not None else (index.headings, "the sources"))
        return index

    if markers is None:
        markers = planmarks.Markers(list(files or []) + declared_files, read_file, main)
    nodes = tree["nodes"]
    for node_id in _top_down(tree):
        node = nodes[node_id]
        declared = node.get("source")
        node["source"] = _place(node, declared, nodes, read_file, get_index, markers)
    _text_order(tree)
    return tree


def _text_order(tree):
    """Siblings placed by their markers in text order: the siblings placed by a
    marker in one file take the places in the list (`order:`) they hold
    together, sorted by their marker's line; every other sibling keeps its
    place. A node's p-number is only its id."""
    nodes = tree["nodes"]
    for kids in [tree["roots"]] + [n["children"] for n in nodes.values()]:
        slots = {}
        for pos, kid in enumerate(kids):
            src = nodes[kid].get("source") or {}
            if src.get("how") == "marker":
                slots.setdefault(src["file"], []).append(pos)
        for positions in slots.values():
            ordered = sorted((kids[p] for p in positions), key=lambda k: nodes[k]["source"]["marker_line"])
            for pos, kid in zip(positions, ordered):
                kids[pos] = kid


def _place(node, declared, nodes, read_file, get_index, markers):
    """The node's place by the rules of `resolve_sources`."""
    none = {"file": declared["file"] if declared else None, "label": declared.get("label") if declared else None,
            "how": "none", "missing": True}
    if declared:
        text = read_file(declared["file"])
        if text is None:
            return dict(none, reason="{} is not among the sources".format(declared["file"]))
        if declared.get("label"):
            needle = "\\label{" + declared["label"] + "}"
            lines = [number for number, line in enumerate(text.splitlines(), 1) for _ in range(line.count(needle))]
            if len(lines) == 1:
                return dict(declared, line=lines[0], how="label")
            return dict(none, reason="\\label{{{}}} occurs {} in {}".format(
                declared["label"], "nowhere" if not lines else "{} times".format(len(lines)), declared["file"]))
    by_marker = markers.place(node["id"])
    if by_marker:
        return by_marker
    if node.get("place") == "marker":
        return planmarks.removed(declared["file"] if declared else None)
    found, reason, count = heading_place(node, nodes, get_index(), declared["file"] if declared else None)
    if found:
        return dict(found, how="heading", label=None)
    if declared or count:                  # a named file without the heading, or a title of several headings
        return dict(none, reason=reason)
    parent = nodes.get(node.get("parent") or "")
    src = parent and parent.get("source")
    if src and not src.get("missing") and src.get("line"):
        return {"file": src["file"], "line": src["line"], "how": "inherited", "from": parent["id"],
                "label": None, "reason": reason}
    if parent:
        reason += "; its parent {} has no place".format(parent["id"])
    return dict(none, reason=reason)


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


def _scope(node, nodes, index, declared_file):
    """The headings a node's title is looked up among, and their name:
    the node's named file and the files it inputs; else its parent's section
    (the headings inside the heading that holds the parent's place;
    the parent's file and the files it inputs when no heading holds it);
    else, for a node without a placed parent, the document (the headings
    reached from the main file through \\input, \\include and \\subfile;
    without a main file, every heading in the sources)."""
    if declared_file:
        return index.in_files(index.closure(declared_file)), declared_file
    parent = nodes.get(node.get("parent") or "")
    src = parent and parent.get("source")
    if src and not src.get("missing") and src.get("line"):
        head = index.containing(src["file"], src["line"])
        if head is not None:
            return index.extent(head), "the section of its parent {}".format(parent["id"])
        return index.in_files(index.closure(src["file"])), "{}, the file of its parent {}".format(src["file"], parent["id"])
    return index.document


def heading_place(node, nodes, index, declared_file=None):
    """The one heading whose title is the node's title, in the node's scope
    (`_scope`). -> (place {file, line, heading, level}, None, 1), or
    (None, reason, n) when n != 1 headings have that title.

    The node's title loses its number ("1.1 Motivation" -> "Motivation") and
    is compared, normalised (`headings.normalise`: case, markup and
    punctuation), with each heading's title and short title, whole."""
    keys = headings.title_keys(node.get("title"))
    if not keys:
        return None, "its title is empty", 0
    scope, where = _scope(node, nodes, index, declared_file)
    group = [h for h in scope if h["level"] in headings.MATCHED and keys[0] in h["keys"]]
    if len(group) == 1:
        best = group[0]
        return {"file": best["file"], "line": best["line"], "heading": best["title"], "level": best["level"]}, None, 1
    title = headings.split_title(node.get("title"))
    if group:
        return None, "several headings ({}) are titled “{}” in {}".format(
            ", ".join("{}:{}".format(h["file"], h["line"]) for h in group), title, where), len(group)
    return None, "no heading is titled “{}” in {}".format(title, where), 0
