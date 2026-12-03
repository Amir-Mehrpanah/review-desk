"""Plan markers: a plan node placed at a paragraph by a comment line above it.

A marker is a line that is exactly `% plan: <node-id>` (the node id is the
plan file's name without .md), directly above a paragraph's first line. The
node's place is that paragraph: from the line after the marker to the last
line before the next blank line (or heading line). Nothing is searched for: a
node is found by its id on marker lines only, and a paragraph by its lines.

Lines are of these kinds (`line_kind`, then `kinds`): blank, marker, comment
(a `%` line that is not a marker), label (only `\\label{...}`), heading (only a
sectioning command with its title, and labels), prose (a line with a character
that TeX typesets as prose: commentmarks.contexts says the text there is
prose, the allow-list commentmarks.PROSE_ENVS: the document body and the items
of itemize, enumerate and description; never math, a float, a table, verbatim or
any other environment, nor a command's argument such as an \\input's file name)
and other (every other line, such as `\\begin{figure}`, display math,
`\\input{...}`, `\\centering`). A paragraph is the prose lines of a run of
lines with no blank or heading line in it: from its first prose line to its
last; a display or a float inside the run splits nothing and its lines are not
the paragraph's text, and a run without a prose line is no paragraph. The
markers above a paragraph are the marker lines directly above its first prose
line.

`check` finds the paragraph changes in every source file that holds at least
one marker:

- an unplanned paragraph: a paragraph with no marker above it; listed under
  the plan node whose section holds it (`section_node`);
- two nodes on one paragraph: two or more markers above one paragraph, or a
  marker that is not directly above a paragraph's first line, or one node id
  on several marker lines, or a marker naming no plan node (that one with the
  parent a Create node would put it under, `create_parent`);
- a removed marker: a node that is placed by a marker (`place: marker` in its
  front matter) and whose id is on no marker line.

A bare marker is a marker line followed by a blank line or by nothing (the
file's end): the place of a paragraph not written yet. Create node takes it:
its paragraph is then the placeholder line PLACEHOLDER, written below the
marker, which the writing loop's writer replaces (the loops' own placeholder,
`wfstore.py insert --stub`, is a paragraph's goal as one line, or this word
when it has none). It stays a conflict ("not followed by a paragraph") for a
node that exists.

Nothing here writes a source file itself; `add_node` writes a new plan file
and hands the source with the new marker to its caller's save (the desk's
"Add node" and `review-desk plan add-node`); `create_node` writes the plan file
of a marker's unknown id (the desk's "Create node" and `review-desk plan
create-node`) and, for a bare marker, hands the source with the placeholder
line to its caller's save. `write_node` is their one writer of plan files.
"""
import os
import re
import tempfile

from . import commentmarks, headings

MARKER = re.compile(r"% plan: (\S+)")
_HEAD = re.compile(r"\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?(?![A-Za-z@])")
_LABELS = re.compile(r"(?:\\label\{[^{}]*\}\s*)+")
# characters that are no typeset text of their own (a command, a group, an argument's brackets, math
# shifts, a comment, an alignment tab, a tie, math-only characters)
_NOT_TEXT = set("\\{}[]$%&~^_#")
PLACEHOLDER = "paragraph"                  # a new paragraph's line below a bare marker (stubText of the loops)
WORDS = 8                                   # the words of a paragraph shown (and put in a new node's title)


def lines_of(text):
    """The text's lines as an editor numbers them (line 1 first), without line ends."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def marker_id(line):
    """The node id of a marker line, else None."""
    match = MARKER.fullmatch(line)
    return match.group(1) if match else None


def _is_heading(clean):
    match = _HEAD.match(clean)
    if not match:
        return False
    pos = headings._skip_space(clean, match.end())
    opt = headings._group(clean, pos, "[", "]")
    if opt:
        pos = headings._skip_space(clean, opt[1])
    arg = headings._group(clean, pos, "{", "}")
    if not arg:
        return False
    rest = clean[arg[1]:].strip()
    return not rest or bool(_LABELS.fullmatch(rest))


def line_kind(line):
    """blank, marker, comment, label, heading or prose (see the module docstring)."""
    if marker_id(line):
        return "marker"
    if not line.strip():
        return "blank"
    clean = headings.strip_comments(line).strip()
    if not clean:
        return "comment"
    if _LABELS.fullmatch(clean):
        return "label"
    if _is_heading(clean):
        return "heading"
    return "prose"


def kinds(text, lines, main=False):
    """The kind of each line of `text` (`lines`: lines_of(text)): line_kind, with
    a prose line that has no character typeset as prose (commentmarks.contexts)
    made "other". `main`: the text is a main file (its preamble is no prose)."""
    out = [line_kind(line) for line in lines]
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1 + (1 if text[at + len(line):at + len(line) + 1] == "\r" else 0)
    queries = {k: [starts[k] + j for j, c in enumerate(lines[k]) if not c.isspace() and c not in _NOT_TEXT]
               for k, kind in enumerate(out) if kind == "prose"}
    ctx = commentmarks.contexts(text, [o for offsets in queries.values() for o in offsets], main)
    for k, offsets in queries.items():
        if not any(ctx.get(o, "") is None for o in offsets):
            out[k] = "other"
    return out


def scan(text, main=False):
    """-> (paragraphs, markers) of one file (`main`: a main file, with a preamble).
    A paragraph is {"line", "end_line" (its first and last prose line),
    "markers": [{"id", "line"}], "words"}; a marker {"id", "line", "paragraph", "bare"}
    where paragraph is the index of the paragraph it is directly above, or None,
    and bare is True for a marker followed by a blank line or the file's end."""
    lines = lines_of(text)
    kind = kinds(text, lines, main)
    paragraphs, above = [], {}
    i = 0
    while i < len(kind):
        if kind[i] in ("blank", "heading"):
            i += 1
            continue
        last = i
        while last + 1 < len(kind) and kind[last + 1] not in ("blank", "heading"):
            last += 1
        prose = [k for k in range(i, last + 1) if kind[k] == "prose"]
        if prose:
            first = prose[0]
            while first > 0 and kind[first - 1] == "marker":
                first -= 1
            marks = [{"id": marker_id(lines[k]), "line": k + 1} for k in range(first, prose[0])]
            for mark in marks:
                above[mark["line"]] = len(paragraphs)
            words = headings.strip_comments("\n".join(lines[k] for k in prose)).split()[:WORDS]
            paragraphs.append({"line": prose[0] + 1, "end_line": prose[-1] + 1, "markers": marks, "words": " ".join(words)})
        i = last + 1
    markers = [{"id": marker_id(lines[k]), "line": k + 1, "paragraph": above.get(k + 1),
                "bare": k + 1 == len(kind) or kind[k + 1] == "blank"}
               for k, kd in enumerate(kind) if kd == "marker"]
    return paragraphs, markers


class Markers:
    """The markers of the source files: `by_id[id]` -> [{"file", "line", "paragraph"
    (the paragraph dict or None)}]; `files[name]` -> (paragraphs, markers) of each
    file that holds a marker (`main`: the main file, read with its preamble)."""

    def __init__(self, files, read_file, main=None):
        self.by_id, self.files = {}, {}
        for name in dict.fromkeys(files or []):
            text = read_file(name)
            if text is None or "% plan: " not in text:
                continue
            paragraphs, markers = scan(text, name == main)
            if not markers:
                continue
            self.files[name] = (paragraphs, markers)
            for mark in markers:
                para = paragraphs[mark["paragraph"]] if mark["paragraph"] is not None else None
                self.by_id.setdefault(mark["id"], []).append({"file": name, "line": mark["line"], "paragraph": para})

    def place(self, node_id):
        """The node's place by its marker: {"file", "line", "end_line", "marker_line",
        "how": "marker"}; {"how": "none", "reason", "conflict": True, ...} when its
        marker is not on exactly one paragraph alone; None when no marker names it."""
        hits = self.by_id.get(node_id) or []
        if not hits:
            return None
        where = ", ".join("{}:{}".format(h["file"], h["line"]) for h in hits)
        if len(hits) > 1:
            return {"how": "none", "missing": True, "conflict": True, "file": hits[0]["file"], "label": None,
                    "reason": "its marker occurs {} times ({})".format(len(hits), where)}
        hit = hits[0]
        para = hit["paragraph"]
        if para is None:
            return {"how": "none", "missing": True, "conflict": True, "file": hit["file"], "label": None,
                    "reason": "its marker at {} is not directly above a paragraph's first line".format(where)}
        if len(para["markers"]) > 1:
            return {"how": "none", "missing": True, "conflict": True, "file": hit["file"], "label": None,
                    "reason": "two nodes on one paragraph: {} above {}:{}".format(
                        ", ".join(m["id"] for m in para["markers"]), hit["file"], para["line"])}
        return {"file": hit["file"], "line": para["line"], "end_line": para["end_line"], "marker_line": hit["line"],
                "how": "marker", "label": None}


def removed(file_name=None):
    """The place of a node placed by a marker (`place: marker`) whose marker is gone."""
    return {"how": "none", "missing": True, "removed": True, "file": file_name, "label": None,
            "reason": "marker removed"}


def section_node(tree, index, file_name, line):
    """The plan node whose section holds line `line` of `file_name`: the node
    placed (by a label or a heading) at the heading whose section holds it,
    else at the heading one level up, and so on. -> (node id, None) or
    (None, reason)."""
    at = {}
    for node in tree["nodes"].values():
        src = node.get("source") or {}
        if src.get("missing") or src.get("how") not in ("label", "heading") or not src.get("line"):
            continue
        head = index.containing(src["file"], src["line"])
        if head is not None:
            at.setdefault((head["file"], head["line"]), []).append(node["id"])
    head = index.section_at(file_name, line)
    while head is not None:
        ids = at.get((head["file"], head["line"])) or []
        if len(ids) == 1:
            return ids[0], None
        if ids:
            return None, "several plan nodes ({}) are placed at the heading {}:{}".format(
                ", ".join(sorted(ids)), head["file"], head["line"])
        head = index.enclosing(head)
    return None, "no plan node is placed at a heading whose section holds it"


def check(tree, files, read_file, main=None, markers=None):
    """The paragraph changes (see the module docstring) of a tree placed by
    `plantree.resolve_sources` with the same `read_file`. ->
    {"unplanned": [{"file", "line", "end_line", "words", "parent", "reason"}],
     "conflicts": [{"file", "line", "nodes", "reason"}],
     "removed": [node id], "files": [names of the files that hold a marker]}"""
    markers = markers or Markers(files, read_file, main)
    index = headings.Index(list(files or []), read_file, main)
    nodes = tree["nodes"]
    unplanned, conflicts = [], []
    for name, (paragraphs, marks) in sorted(markers.files.items()):
        for para in paragraphs:
            if not para["markers"]:
                parent, reason = section_node(tree, index, name, para["line"])
                unplanned.append({"file": name, "line": para["line"], "end_line": para["end_line"],
                                  "words": para["words"], "parent": parent, "reason": reason})
            elif len(para["markers"]) > 1:
                conflicts.append({"file": name, "line": para["line"], "nodes": [m["id"] for m in para["markers"]],
                                  "reason": "two nodes on one paragraph"})
        for mark in marks:
            if mark["paragraph"] is None:
                conflicts.append({"file": name, "line": mark["line"], "nodes": [mark["id"]],
                                  "reason": "a marker not followed by a paragraph"})
            if mark["id"] not in nodes:   # Create node: under `parent`, else `why` not
                parent, why = create_parent(tree, index, markers, name, mark)
                conflicts.append({"file": name, "line": mark["line"], "nodes": [mark["id"]],
                                  "reason": "a marker naming no plan node", "parent": parent, "why": why})
    for node_id, hits in sorted(markers.by_id.items()):
        if len(hits) > 1:
            for hit in hits:
                conflicts.append({"file": hit["file"], "line": hit["line"], "nodes": [node_id],
                                  "reason": "one node on {} markers".format(len(hits))})
    gone = sorted(i for i, n in nodes.items() if (n.get("source") or {}).get("removed"))
    return {"unplanned": unplanned, "conflicts": conflicts, "removed": gone, "files": sorted(markers.files)}


class PlanNodeError(Exception):
    """A paragraph's node that cannot be added as asked; nothing was written."""


def add_node(plan_dir, tree, taken, file_name, text, line, parent_id, save, main=False):
    """Add the plan node of the paragraph whose first prose line is line `line`
    of `file_name` (its text `text`; `main`: the main file) under `parent_id`:
    the plan file `<parent>-p<N>` (next_id, `taken`: the ids not to use again;
    node_text) and the text with its marker above that line, given to
    `save(new text)`; when the save fails the plan file is removed again.
    PlanNodeError when the line is not the first line of a prose paragraph,
    the paragraph has a marker above it, or `parent_id` is no plan node.
    -> the new node id"""
    para = next((p for p in scan(text, main)[0] if p["line"] == line), None)
    if para is None:
        raise PlanNodeError("{}:{} is not the first line of a prose paragraph".format(file_name, line))
    if para["markers"]:
        raise PlanNodeError("the paragraph at {}:{} has a marker already ({})".format(
            file_name, line, ", ".join(m["id"] for m in para["markers"])))
    parent = tree["nodes"].get(parent_id)
    if not parent:
        raise PlanNodeError("no plan node {}".format(parent_id))
    node_id = next_id(plan_dir, parent_id, taken)
    write_node(plan_dir, tree, node_id, parent_id, file_name, parent["status"],
               number=title_number(parent["title"]), words=para["words"])
    try:
        save(insert_marker(text, line, node_id))
    except BaseException:
        os.unlink(os.path.join(plan_dir, node_id + ".md"))
        raise
    return node_id


def write_node(plan_dir, tree, node_id, parent_id, file_name, status, number="", words="", title=None):
    """The one writer of a new plan file (Add node, Create node): `<node_id>.md`
    under `parent_id` (node_text, with the project of the parent's plan file).
    PlanNodeError when the file exists; nothing is overwritten."""
    from . import plantree          # plantree imports this module
    with open(os.path.join(plan_dir, tree["nodes"][parent_id]["file"]), encoding="utf-8", errors="replace") as handle:
        project = plantree.split_front_matter(handle.read())[0].get("project")
    new = node_text(node_id, parent_id, number, words, file_name, project if isinstance(project, str) else None,
                    status, title)
    try:
        create_file(plan_dir, node_id + ".md", new)
    except FileExistsError:
        raise PlanNodeError("a plan file {}.md exists already; nothing was written".format(node_id))


SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def create_parent(tree, index, markers, file_name, mark):
    """The parent a node named by a marker `mark` ({"id", "line", "paragraph"} of
    `markers.files[file_name]`) that names no plan node would get: the node whose
    section holds its paragraph, or a bare marker's line (section_node). -> (parent
    id, None) or (None, why) when the marker is neither bare nor exactly one
    paragraph's one marker, or the id is no plan file name."""
    node_id = mark["id"]
    if node_id in tree["nodes"]:
        return None, "{} is a plan node already".format(node_id)
    if not SAFE_ID.fullmatch(node_id) or node_id.endswith(".md"):
        return None, "{} is no plan file name".format(node_id)
    if len(markers.by_id.get(node_id) or []) > 1:
        return None, "{} is on {} marker lines".format(node_id, len(markers.by_id[node_id]))
    if mark["paragraph"] is None:
        if mark["bare"]:
            return section_node(tree, index, file_name, mark["line"])
        return None, "the marker at {}:{} is neither directly above a prose paragraph nor followed by a blank line".format(
            file_name, mark["line"])
    para = markers.files[file_name][0][mark["paragraph"]]
    if len(para["markers"]) > 1:
        return None, "two nodes on one paragraph at {}:{}".format(file_name, para["line"])
    return section_node(tree, index, file_name, para["line"])


def create_node(plan_dir, tree, files, read_file, file_name, line, node_id, main=None, markers=None, save=None):
    """Create node: the plan file of the id that the marker at line `line` of
    `file_name` names and that has no plan file: exactly that id, `place:
    marker`, status backlog, the id as its title, under the node whose section
    holds the paragraph (create_parent). For a bare marker the text with the
    placeholder line below it (insert_placeholder) goes to `save(new text)`
    (when the save fails the plan file is removed again). `tree`: placed by
    plantree.resolve_sources with the same `read_file`. PlanNodeError when that
    line is not the marker `% plan: <node_id>`, create_parent gives no parent,
    or the marker is bare and there is no `save`. -> the parent id"""
    markers = markers or Markers(files, read_file, main)
    mark = next((m for m in (markers.files.get(file_name) or ((), ()))[1] if m["line"] == line), None)
    if mark is None or mark["id"] != node_id:
        raise PlanNodeError("{}:{} is not the marker % plan: {}".format(file_name, line, node_id))
    index = headings.Index(list(files or []), read_file, main)
    parent, why = create_parent(tree, index, markers, file_name, mark)
    if not parent:
        raise PlanNodeError("no node {} is created: {}".format(node_id, why))
    if mark["paragraph"] is None and save is None:
        raise PlanNodeError("no node {} is created: its marker is followed by no paragraph, and the source cannot be saved "
                            "with a placeholder line".format(node_id))
    write_node(plan_dir, tree, node_id, parent, file_name, "backlog", title=node_id)
    if mark["paragraph"] is None:
        try:
            save(insert_placeholder(read_file(file_name), line))
        except BaseException:
            os.unlink(os.path.join(plan_dir, node_id + ".md"))
            raise
    return parent


def insert_placeholder(text, line):
    """The text with the line PLACEHOLDER inserted below line `line` (1-based, a bare marker)."""
    parts = text.split("\n")
    end = "\r" if parts[line - 1].endswith("\r") else ""
    return "\n".join(parts[:line] + [PLACEHOLDER + end] + parts[line:])


def insert_marker(text, line, node_id):
    """The text with the marker of `node_id` inserted above line `line` (1-based)."""
    parts = text.split("\n")
    end = "\r" if parts[line - 1].endswith("\r") else ""
    return "\n".join(parts[:line - 1] + ["% plan: " + node_id + end] + parts[line - 1:])


def next_id(plan_dir, parent, taken=()):
    """`<parent>-p<N>` with N one more than the largest N of such a plan file
    or of an id in `taken` (a removed node's number is not used again)."""
    pattern = re.compile(re.escape(parent) + r"-p(\d+)")
    numbers = [int(m.group(1)) for m in (pattern.fullmatch(n[:-3]) for n in os.listdir(plan_dir) if n.endswith(".md")) if m]
    numbers += [int(m.group(1)) for m in (pattern.fullmatch(t) for t in taken) if m]
    return "{}-p{}".format(parent, max(numbers, default=0) + 1)


def node_text(node_id, parent, number, words, file_name, project=None, status="", title=None):
    """A plan file in the plans tool's format: front matter, then the body. The
    title is `title` as given, else `<number> p<N> -- <words>`; `order: N` for an
    id that ends in `-p<N>`."""
    order = re.search(r"-p(\d+)$", node_id)
    if title is None:
        title = "{} -- {}".format(" ".join(x for x in (number, "p" + order.group(1) if order else "") if x), words)
    head = ["---", "plan: " + node_id] + (["project: " + project] if project else []) + [
        "parent: " + parent, "status: " + (status or "draft")] + (["order: " + order.group(1)] if order else []) + [
        "title: " + title, "place: marker", "---"]
    body = ["", "# " + title, "", "**Source:** `{}`.".format(file_name), "",
            "A paragraph of `{}`, placed by its marker `% plan: {}` in the source.".format(parent, node_id), ""]
    return "\n".join(head + body)


def create_file(plan_dir, name, text):
    """Write a new file `name` in `plan_dir` whole (a temporary file, then a link
    that fails when the file exists): FileExistsError if it does."""
    fd, tmp = tempfile.mkstemp(dir=plan_dir, prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.link(tmp, os.path.join(plan_dir, name))
    finally:
        os.unlink(tmp)


def title_number(title):
    """The number a plan title starts with ("1.1.3 A lesson" -> "1.1.3"), else ""."""
    match = headings._NUMBER.match(str(title or ""))
    return re.sub(r"\s*p\d+$", "", match.group(0).strip()).rstrip(".") if match else ""
