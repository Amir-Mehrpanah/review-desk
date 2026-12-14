"""Plan sync: bring the plan tree in line with the LaTeX sources.

Over every file reached from the main file (\\input, \\include, \\subfile), the
files the config's `exclude` names left out (`compute` finds the changes,
`apply` makes them, `run` does both under the project's lock):

- a heading at one of the config's `levels` that no plan node is placed at (by
  a label or by its title) gets a node `<parent>-s<N>` (N the first free
  number, as the writing loops' `wfstore.py add-unit`) under the node of the
  heading that encloses it: its **Source:** is the file and the heading's
  \\label, else the file alone and the node is placed by its title
  (`place: heading`); a heading that would not be placed so is skipped;
- a prose paragraph without a marker gets a node `<parent>-p<N>` under the
  node of its innermost section, and its marker `% plan: <id>` (as Add node,
  planmarks.add_node);
- a node placed by a marker whose section's node is not its parent is moved
  there (its id kept);
- two markers on one paragraph, one id on several paragraphs, a marker inside
  a paragraph (two paragraphs merged): the first is kept, the other marker
  line is deleted and counts as removed;
- a marker naming no plan node: its node made with that id, or taken back
  from the archive;
- a node whose place is gone (a `place: marker` node whose id is on no marker
  line, a node whose \\label is in no source file, a `place: heading` node
  whose title is no heading's) gets the `removed_status` and moves, with its
  goal data, into the plan dir's `archive` directory; nothing is deleted. A
  node in one of the `keep_status` statuses (a task not written yet) and a
  node with children left stay.

A node still placed keeps its status of its own; then the plans tool's roll-up
(vendor/plans.py: rollup_rule) is applied over the whole tree, so an inner node
whose children are all done is done, one with a trial child is trial, and so
on -- a dry run lists those changes as the tree would be after the sync. The last run's result is in
<data>/review/<project>/plan-sync.json; a run holds .plan-sync.lock there
(`status` says "running" while it is held) and the project's save-and-commit
lock (.commit.lock, server.App.lock), so it never runs beside a desk save, a
commit or another sync.
"""
import fnmatch
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time

from . import bundle, goaldata, headings, planmarks, plantree, repo, source, statusedit, util

DEFAULTS = {
    "levels": ["chapter", "section", "subsection", "subsubsection"],
    "exclude": [],
    "new_status": "draft",
    "removed_status": "stale",
    "keep_status": ["backlog"],
    "archive": ".archive",
    "auto": True,
}
_LABEL = re.compile(r"\\label\{([^{}]*)\}")


class PlanSyncError(Exception):
    pass


def settings(entry, required=True):
    """The project's `plan_sync` config with the defaults filled in; None when the
    project has none (and `required`), else the defaults. PlanSyncError for a
    bad value."""
    raw = (entry or {}).get("plan_sync")
    if raw is None:
        if required:
            return None
        raw = {}
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise PlanSyncError("plan_sync must be an object")
    opts = dict(DEFAULTS, **raw)
    bad = [k for k in raw if k not in DEFAULTS]
    if bad:
        raise PlanSyncError("unknown plan_sync key(s): {} (known: {})".format(", ".join(bad), ", ".join(DEFAULTS)))
    for key in ("new_status", "removed_status"):
        if opts[key] not in statusedit.PLAN_STATUSES:
            raise PlanSyncError("plan_sync {} {!r} is no status of the plans tool ({})".format(
                key, opts[key], ", ".join(statusedit.PLAN_STATUSES)))
    unknown = [lv for lv in opts["levels"] if lv not in headings.LEVELS]
    if unknown:
        raise PlanSyncError("plan_sync levels: unknown level(s) {}".format(", ".join(unknown)))
    if not opts["archive"] or os.sep in opts["archive"].strip(os.sep) or opts["archive"] in (".", ".."):
        raise PlanSyncError("plan_sync archive must be one directory name")
    return opts


def auto(entry):
    """Whether the project's syncs run by themselves (after saves, commits, publish)."""
    try:
        opts = settings(entry)
    except PlanSyncError:
        return False
    return bool(opts and opts["auto"] and entry.get("plan_dir"))


# ---- what to change ---------------------------------------------------------------
class Plan:
    """The changes of one sync: `changes` [{"kind", "node", "text", ...}] in the
    order they are made, `skipped` [text], and the writes: `new` {id: plan file
    text}, `tex` {file: [("insert", line, id) | ("delete", line, id)]},
    `parents` {id: new parent}, `sources` {id: (old file, new file)},
    `archive` {id: reason}, `restore` {id: parent}, `files_of` {new paragraph id: file}."""

    def __init__(self):
        self.changes, self.skipped = [], []
        self.new, self.tex, self.parents, self.sources, self.archive, self.restore = {}, {}, {}, {}, {}, {}
        self.files_of = {}

    def say(self, kind, node, text, **extra):
        self.changes.append(dict(extra, kind=kind, node=node, text=text))

    def texts(self):
        return [c["text"] for c in self.changes]


def _excluded(name, opts):
    return any(fnmatch.fnmatch(name, pattern) for pattern in opts["exclude"])


def _archived(plan_dir, opts):
    path = os.path.join(plan_dir, opts["archive"])
    if not os.path.isdir(path):
        return set()
    return {n[:-3] for n in os.listdir(path) if n.endswith(".md") and not n.startswith(".")}


def _heading_labels(text, head):
    """The labels on a heading's line and on the label-only lines right after it."""
    lines = planmarks.lines_of(text)
    k = head["line"] - 1
    found = _LABEL.findall(headings.strip_comments(lines[k])) if k < len(lines) else []
    k += 1
    while k < len(lines) and planmarks.line_kind(lines[k]) == "label":
        found += _LABEL.findall(lines[k])
        k += 1
    return found


def _project_of(plan_dir, node):
    try:
        with open(os.path.join(plan_dir, node["file"]), encoding="utf-8", errors="replace") as handle:
            value = plantree.split_front_matter(handle.read())[0].get("project")
    except (OSError, KeyError):
        return None
    return value if isinstance(value, str) else None


def section_text(node_id, parent, project, status, order, title, file_name, label):
    """A plan file of a section node made by plan sync."""
    head = ["---", "plan: " + node_id] + (["project: " + project] if project else []) + [
        "parent: " + parent, "status: " + status, "order: {}".format(order), "title: " + title] + (
        [] if label else ["place: heading"]) + ["---"]
    where = "**Source:** `{}`{}.".format(file_name, ", label `{}`".format(label) if label else "")
    body = ["", "# " + title, "", where, "",
            "A section of `{}`, made by plan sync for its heading in the source.".format(parent), ""]
    return "\n".join(head + body)


def compute(plan_dir, read, names, main, opts):
    """The changes that bring the plan in `plan_dir` in line with the sources:
    `read(name)` -> text or None, `names` every source file, `main` the main
    file. Nothing is written. -> Plan"""
    out = Plan()
    tree = plantree.load(plan_dir)
    markers = planmarks.Markers(names, read, main)
    plantree.resolve_sources(tree, read, files=names, main=main, markers=markers)
    nodes = tree["nodes"]
    index = headings.Index(list(names), read, main)
    reached = [f for f in index.closure(main) if read(f) is not None] if read(main) is not None else []
    edited = [f for f in reached if not _excluded(f, opts)]
    archived = _archived(plan_dir, opts)
    taken = set(nodes) | set(markers.by_id) | archived
    parent_of = {i: n["parent"] for i, n in nodes.items()}
    projects = {}

    def project(node_id):
        if node_id not in projects:
            projects[node_id] = _project_of(plan_dir, nodes[node_id]) if node_id in nodes else None
        return projects[node_id]

    # labels: where each occurs (raw text, as plantree._place counts them)
    label_at = {}
    for name in names:
        text = read(name)
        for number, line in enumerate((text or "").split("\n"), 1):
            for label in _LABEL.findall(line):
                label_at.setdefault(label, []).append((name, number))

    gone = {}   # node id -> why its place is gone
    for node_id, node in nodes.items():
        src, declared = node.get("source") or {}, None
        if not src.get("missing"):
            continue
        declared = src.get("file")
        if src.get("label") and declared:
            hits = label_at.get(src["label"], [])
            if len(hits) == 1 and hits[0][0] != declared and not _excluded(hits[0][0], opts):
                out.sources[node_id] = (declared, hits[0][0])
                node["source"] = {"file": hits[0][0], "label": src["label"], "line": hits[0][1], "how": "label"}
                out.say("source", node_id, "{}: its label {} moved from {} to {}".format(
                    node_id, src["label"], declared, hits[0][0]), file=hits[0][0], line=hits[0][1])
            elif not hits and declared in edited:
                gone[node_id] = "its label {} is in no source file".format(src["label"])
        elif node.get("place") == "heading" and declared in edited:
            found, _, count = plantree.heading_place(node, nodes, index, declared)
            if not found and count == 0:
                gone[node_id] = "no heading in {} is titled “{}”".format(declared, headings.split_title(node["title"]))

    # the heading each section node is placed at
    at = {}
    for node_id, node in nodes.items():
        src = node.get("source") or {}
        if src.get("missing") or src.get("how") not in ("label", "heading") or not src.get("line"):
            continue
        head = index.containing(src["file"], src["line"])
        if head is None or (src["how"] == "label" and src["line"] - head["line"] > 2):
            continue   # a label in the section's text (a figure's), not the heading's
        at.setdefault((head["file"], head["line"]), []).append(node_id)

    def node_at(head):
        """The node placed at the heading whose section holds `head` (itself first). -> (id, None) | (None, why)"""
        while head is not None:
            ids = at.get((head["file"], head["line"])) or []
            if len(ids) == 1:
                return ids[0], None
            if ids:
                return None, "several plan nodes ({}) are placed at the heading {}:{}".format(
                    ", ".join(sorted(ids)), head["file"], head["line"])
            head = index.enclosing(head)
        return None, "no plan node is placed at a heading whose section holds it"

    def free(prefix):
        n = 1
        while "{}{}".format(prefix, n) in taken or os.path.exists(os.path.join(plan_dir, "{}{}.md".format(prefix, n))):
            n += 1
        taken.add("{}{}".format(prefix, n))
        return "{}{}".format(prefix, n)

    orders_new = {}

    def next_order(parent):
        orders = []
        for kid, p in parent_of.items():
            if p == parent:
                try:
                    orders.append(float((nodes.get(kid) or {}).get("order") or orders_new.get(kid, "")))
                except ValueError:
                    pass
        return int(max(orders, default=0)) + 1

    # the parents of the paragraphs placed by a marker, by the heading whose section holds them
    placed_at = {i for ids in at.values() for i in ids}
    kin = {}
    for name in edited:
        for para in (markers.files.get(name) or ((), ()))[0]:
            node = nodes.get(para["markers"][0]["id"]) if len(para["markers"]) == 1 else None
            head = index.section_at(name, para["line"])
            if node is not None and head is not None:
                kin.setdefault((head["file"], head["line"]), set()).add(node["parent"])

    # 1. headings without a node
    adopted = set()
    for head in index.headings:
        if not head["reached"] or head["level"] not in opts["levels"] or _excluded(head["file"], opts):
            continue
        if at.get((head["file"], head["line"])):
            continue
        # its paragraphs' one parent, a node placed at no heading: that node is the heading's (nothing written)
        parents = kin.get((head["file"], head["line"])) or set()
        if len(parents) == 1:
            (one,) = parents
            if one and one in nodes and one not in placed_at and one not in adopted and one not in gone:
                adopted.add(one)
                at[(head["file"], head["line"])] = [one]
                continue
        parent, why = node_at(index.enclosing(head))
        if parent is None and not why.startswith("several") and len(tree["roots"]) == 1:
            parent = tree["roots"][0]
        where = "{}:{}".format(head["file"], head["line"])
        if parent is None:
            out.skipped.append("heading {} “{}”: {}".format(where, head["title"], why))
            continue
        text = read(head["file"])
        labels = [lb for lb in _heading_labels(text, head) if len(label_at.get(lb, [])) == 1]
        label = labels[0] if labels else None
        title = " ".join(head["title"].split())
        if label is None:   # placed by its title: only when that finds exactly this heading
            probe = {"id": "", "title": title, "parent": parent}
            found = plantree.heading_place(probe, nodes, index, head["file"])[0]
            if not found or (found["file"], found["line"]) != (head["file"], head["line"]):
                out.skipped.append("heading {} “{}”: it has no \\label and its title is not unique in {}".format(
                    where, title, head["file"]))
                continue
        node_id = free(parent + "-s")
        order = next_order(parent)
        orders_new[node_id] = str(order)
        parent_of[node_id] = parent
        projects[node_id] = project(parent)
        out.new[node_id] = section_text(node_id, parent, projects[node_id], opts["new_status"], order, title,
                                        head["file"], label)
        at[(head["file"], head["line"])] = [node_id]
        out.say("new-section", node_id, "new node {} under {} for the {} {} “{}”{}".format(
            node_id, parent, head["level"], where, title, " (label {})".format(label) if label else " (by its title)"),
            parent=parent, file=head["file"], line=head["line"])

    def section_of(name, line):
        return node_at(index.section_at(name, line))

    # 2. paragraphs and their markers
    kept, seen = set(), set()
    for name in edited:
        text = read(name)
        paragraphs, marks = markers.files.get(name) or planmarks.scan(text, name == main)
        edits = out.tex.setdefault(name, [])
        for para in paragraphs:
            keeper = None
            for mark in para["markers"]:
                if keeper is None and mark["id"] not in seen:
                    keeper = mark
                    seen.add(mark["id"])
                    continue
                edits.append(("delete", mark["line"], mark["id"]))
                out.say("drop-marker", mark["id"], "{}:{}: marker of {} deleted ({})".format(
                    name, mark["line"], mark["id"], "the paragraph's second marker" if keeper else
                    "its id is on an earlier paragraph"), file=name, line=mark["line"])
            parent, why = section_of(name, para["line"])
            where = "{}:{}".format(name, para["line"])
            if keeper is None:
                if parent is None:
                    out.skipped.append("paragraph {} “{}”: {}".format(where, para["words"], why))
                    continue
                node_id = planmarks.next_id(plan_dir, parent, taken)
                taken.add(node_id)
                kept.add(node_id)
                parent_of[node_id] = parent
                number = planmarks.title_number((nodes.get(parent) or {}).get("title") or "")
                out.new[node_id] = planmarks.node_text(node_id, parent, number, para["words"], name, project(parent),
                                                       opts["new_status"])
                out.files_of[node_id] = name
                edits.append(("insert", para["line"], node_id))
                out.say("new-paragraph", node_id, "new node {} under {} for the paragraph {} “{}”".format(
                    node_id, parent, where, para["words"]), parent=parent, file=name, line=para["line"])
                continue
            node_id = keeper["id"]
            kept.add(node_id)
            node = nodes.get(node_id)
            if node is not None:
                by_marker = node.get("place") == "marker" or (node.get("source") or {}).get("how") == "marker"
                if by_marker and parent and parent_of.get(node_id) != parent and parent != node_id:
                    out.parents[node_id] = parent
                    out.say("move", node_id, "{} moved from {} to {} (its paragraph {} is in that section)".format(
                        node_id, parent_of.get(node_id) or "the top", parent, where), parent=parent, was=parent_of.get(node_id))
                    parent_of[node_id] = parent
            elif parent is None:
                out.skipped.append("marker {}:{} of {}: {}".format(name, keeper["line"], node_id, why))
            elif node_id in archived:
                out.restore[node_id] = parent
                parent_of[node_id] = parent
                out.say("restore", node_id, "{} taken back from the archive under {} (its marker is at {})".format(
                    node_id, parent, where), parent=parent)
            elif planmarks.SAFE_ID.fullmatch(node_id) and not node_id.endswith(".md"):
                number = planmarks.title_number((nodes.get(parent) or {}).get("title") or "")
                out.new[node_id] = planmarks.node_text(node_id, parent, number, para["words"], name, project(parent),
                                                       opts["new_status"])
                parent_of[node_id] = parent
                out.say("new-paragraph", node_id, "new node {} under {} for its marker at {}".format(
                    node_id, parent, where), parent=parent, file=name, line=para["line"])
            else:
                out.skipped.append("marker {}:{}: {} is no plan file name".format(name, keeper["line"], node_id))
        # a marker inside a paragraph (two merged): deleted, counts as removed
        for mark in marks:
            if mark["paragraph"] is not None:
                continue
            if mark["bare"]:
                kept.add(mark["id"])     # a bare marker: the place of a paragraph not written yet
                continue
            inside = next((p for p in paragraphs if p["line"] < mark["line"] <= p["end_line"]), None)
            if inside is None:
                kept.add(mark["id"])
                continue
            edits.append(("delete", mark["line"], mark["id"]))
            out.say("drop-marker", mark["id"], "{}:{}: marker of {} deleted (inside the paragraph at {}:{})".format(
                name, mark["line"], mark["id"], name, inside["line"]), file=name, line=mark["line"])
        if not edits:
            del out.tex[name]

    # markers outside the files edited still place their nodes
    for name, (_, marks) in markers.files.items():
        if name not in edited:
            kept.update(m["id"] for m in marks)

    # 3. nodes whose place is gone
    for node_id, node in nodes.items():
        if node.get("place") == "marker" and node_id not in kept:
            gone.setdefault(node_id, "its marker is gone")
    for node_id in sorted(gone):
        status = nodes[node_id].get("status") or ""
        if status in opts["keep_status"]:
            continue
        out.archive[node_id] = gone[node_id]
    while True:   # a node with children not archived stays (and so do its ancestors in the archive list)
        stay = [i for i in out.archive if any(p == i and k not in out.archive for k, p in parent_of.items())]
        if not stay:
            break
        for node_id in stay:
            kids = sorted(k for k, p in parent_of.items() if p == node_id and k not in out.archive)
            out.skipped.append("{} is not archived ({}): it has children ({})".format(node_id, out.archive.pop(node_id),
                                                                                     ", ".join(kids)))
    for node_id in sorted(out.archive):
        out.say("archive", node_id, "{} archived, status {} ({})".format(node_id, opts["removed_status"],
                                                                         out.archive[node_id]))
    return out


# ---- writing ----------------------------------------------------------------------
def set_fields(path, fields):
    """Set (value None: remove) front-matter keys of a plan file, atomically."""
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None) if lines and lines[0].strip() == "---" else None
    if end is None:
        raise PlanSyncError("{} has no front matter".format(path))
    for key, value in fields.items():
        at = next((i for i in range(1, end) if lines[i].split(":", 1)[0].strip() == key and not lines[i][:1].isspace()), None)
        if value is None:
            if at is not None:
                del lines[at]
                end -= 1
        elif at is not None:
            lines[at] = "{}: {}".format(key, value)
        else:
            lines.insert(end, "{}: {}".format(key, value))
            end += 1
    _write(path, "\n".join(lines))


def _write(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def edit_text(text, ops):
    """-> (the text with the marker inserts and deletes of `ops` made, the steps [start, length, new text]
    of those edits, in order, as offsets into `text`). Each step is stated where its edit is made."""
    lines = text.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    steps = []
    for kind, line, node_id in sorted(ops, key=lambda op: op[1], reverse=True):
        if kind == "insert":
            end = "\r" if lines[line - 1].endswith("\r") else ""
            marker = "% plan: " + node_id + end
            lines.insert(line - 1, marker)
            steps.append([starts[line - 1], 0, marker + "\n"])
        else:
            gone = lines.pop(line - 1)
            if line - 1 == len(lines) and line > 1:   # the last line: the newline before it goes
                steps.append([starts[line - 1] - 1, len(gone) + 1, ""])
            else:
                steps.append([starts[line - 1], len(gone) + (1 if line - 1 < len(lines) else 0), ""])
    steps.reverse()
    return "\n".join(lines), steps


def _move(plan_dir, archive_dir, name, into_archive):
    src, dst = (os.path.join(plan_dir, name), os.path.join(archive_dir, name)) if into_archive else \
        (os.path.join(archive_dir, name), os.path.join(plan_dir, name))
    if not os.path.exists(src):
        return
    if os.path.exists(dst):   # an older copy there: kept under a stamped name (no .md: no plan file)
        os.replace(dst, "{}.{}".format(dst, time.strftime("%Y%m%dT%H%M%S", time.gmtime())))
    os.replace(src, dst)


def apply(plan_dir, plan, read_raw, save, opts):
    """Make the changes of `plan`: the new plan files, the marker edits of each
    source file (`read_raw(name)` -> (text, sha), `save(name, new text, sha, text, steps)`; a
    file that cannot be saved takes its new nodes back and is an error), the
    moves, the restores and the archive. -> [error texts]"""
    errors = []
    archive_dir = os.path.join(plan_dir, opts["archive"])
    made = []
    for node_id, text in plan.new.items():
        try:
            planmarks.create_file(plan_dir, node_id + ".md", text)
            made.append(node_id)
        except FileExistsError:
            errors.append("{}.md exists already; not written".format(node_id))
    for name, ops in plan.tex.items():
        text, sha = read_raw(name)
        try:
            if text is None:
                raise repo.Conflict("{} is gone".format(name))
            new_text, steps = edit_text(text, ops)
            save(name, new_text, sha, text, [steps])
        except repo.Conflict as error:
            errors.append("{}: {}".format(name, error))
            for node_id in [i for i, f in plan.files_of.items() if f == name and i in made]:
                os.unlink(os.path.join(plan_dir, node_id + ".md"))
    for node_id, parent in plan.parents.items():
        set_fields(os.path.join(plan_dir, node_id + ".md"), {"parent": parent})
    for node_id, (old, new) in plan.sources.items():
        path = os.path.join(plan_dir, node_id + ".md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        _write(path, text.replace("**Source:** `{}`".format(old), "**Source:** `{}`".format(new), 1))
    for node_id, parent in plan.restore.items():
        with util.file_lock(goaldata.lock_path(plan_dir, node_id)):
            _move(plan_dir, archive_dir, node_id + ".md", False)
            _move(plan_dir, archive_dir, node_id + goaldata.SUFFIX, False)
        path = os.path.join(plan_dir, node_id + ".md")
        with open(path, encoding="utf-8") as handle:
            was = plantree.split_front_matter(handle.read())[0].get("archived_status")
        set_fields(path, {"parent": parent, "status": was if isinstance(was, str) and was else None,
                          "archived_status": None, "archived": None})
    if plan.archive:
        os.makedirs(archive_dir, exist_ok=True)
    for node_id, why in plan.archive.items():
        path = os.path.join(plan_dir, node_id + ".md")
        with open(path, encoding="utf-8") as handle:
            was = plantree.split_front_matter(handle.read())[0].get("status")
        set_fields(path, {"status": opts["removed_status"], "archived_status": was if isinstance(was, str) and was else None,
                          "archived": "{} ({})".format(util.now(), why)})
        with util.file_lock(goaldata.lock_path(plan_dir, node_id)):
            _move(plan_dir, archive_dir, node_id + ".md", True)
            _move(plan_dir, archive_dir, node_id + goaldata.SUFFIX, True)
    return errors


# ---- the roll-up ------------------------------------------------------------------
def _plans_tool():
    """The bundled plans tool (vendor/plans.py) as a module: its loader and roll-up."""
    global _PLANS
    if _PLANS is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "plans.py")
        spec = importlib.util.spec_from_file_location("reviewdesk_vendor_plans", path)
        _PLANS = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_PLANS)
    return _PLANS


_PLANS = None


def after_sync(plan_dir, plan, opts):
    """The plans tool's tree (`load`) as `plan` would leave it: its new nodes,
    moves and restores made, its archived nodes gone. For a dry run's roll-up."""
    tool = _plans_tool()
    plans = tool.load(plan_dir)[0]
    for node_id, text in plan.new.items():
        fields = plantree.split_front_matter(text)[0]
        plans[node_id] = {"plan": node_id, "parent": fields.get("parent"), "status": fields.get("status"),
                          "order": fields.get("order"), "path": os.path.join(plan_dir, node_id + ".md")}
    for node_id, parent in plan.parents.items():
        if node_id in plans:
            plans[node_id] = dict(plans[node_id], parent=parent)
    for node_id, parent in plan.restore.items():
        fields = tool.parse_frontmatter(os.path.join(plan_dir, opts["archive"], node_id + ".md")) or {}
        was = fields.get("archived_status") or fields.get("status")
        plans[node_id] = dict(fields, plan=node_id, parent=parent, status=was or None,
                              path=os.path.join(plan_dir, node_id + ".md"))
    for node_id in plan.archive:
        plans.pop(node_id, None)
    return plans


def rollup(plans):
    """The plans tool's roll-up over every inner node: [(id, written, rolled)]."""
    return _plans_tool().rollup_changes(plans)


def rollup_text(change):
    node_id, was, status = change
    return "{}: status {} -> {} (roll-up of its children)".format(node_id, was or "none", status)


# ---- running ----------------------------------------------------------------------
def _root(data_dir, project_id):
    return os.path.join(data_dir, "review", util.safe_name(project_id))


def status_path(data_dir, project_id):
    return os.path.join(_root(data_dir, project_id), "plan-sync.json")


def lock_path(data_dir, project_id):
    return os.path.join(_root(data_dir, project_id), ".plan-sync.lock")


def _sources(entry, data_dir):
    """(names, read_raw, save) of a project's working tree: through its git
    repository (source.Source) when it has one, else the files on disk."""
    root = entry["latex_root"]
    names = bundle.source_files(root, tracked_only=True)
    src = source.Source.for_project(root, data_dir, entry["id"], bare=True)
    if src is None:
        raise repo.Conflict("{} is not a directory".format(root))

    def read_raw(name):
        data, sha = src.read(name)
        return (data.decode("utf-8", errors="replace") if data is not None else None), sha

    def save(name, text, sha, base, steps):   # a change on disk since the read: merged by paragraph
        src.save(name, text, sha, base, partial=False, steps=steps)
    return names, read_raw, save


def run(entry, data_dir, dry_run=False):
    """One sync of the project `entry` (config.Config.project). A dry run computes
    the changes with the defaults when the project has no plan_sync config and
    writes nothing; a real run needs the config, holds the sync lock and the
    project's lock and records its result (`status`).
    -> {"changes": [text], "skipped": [text], "errors": [text]}"""
    opts = settings(entry, required=not dry_run)
    if opts is None:
        raise PlanSyncError("plan sync is off for project {}: its config has no plan_sync".format(entry["id"]))
    plan_dir = entry.get("plan_dir")
    if not plan_dir or not os.path.isdir(plan_dir):
        raise PlanSyncError("project {} has no plan directory".format(entry["id"]))

    def once():
        names, read_raw, save = _sources(entry, data_dir)
        texts = {}

        def read(name):
            if name not in texts:
                texts[name] = read_raw(name)
            return texts[name][0]

        plan = compute(plan_dir, read, names, entry["main"], opts)
        if dry_run:
            errors, rolled = [], rollup(after_sync(plan_dir, plan, opts))
        else:
            errors = apply(plan_dir, plan, lambda n: texts.get(n) or read_raw(n), save, opts)
            plans = _plans_tool().load(plan_dir)[0]
            rolled = rollup(plans)
            _plans_tool().write_rollup(plans, rolled)
        for change in rolled:
            plan.say("rollup", change[0], rollup_text(change), was=change[1], status=change[2])
        return {"changes": plan.texts(), "skipped": plan.skipped, "errors": errors}

    if dry_run:
        return once()
    root = _root(data_dir, entry["id"])
    with util.file_lock(lock_path(data_dir, entry["id"])):
        with util.file_lock(os.path.join(root, ".commit.lock")):
            record = {"started": util.now()}
            try:
                record.update(once())
                record["state"] = "error" if record["errors"] else "ok"
                record["error"] = "; ".join(record["errors"])
            except Exception as error:   # recorded for the page, then raised
                record.update(state="error", error="{}: {}".format(type(error).__name__, error), changes=[], skipped=[])
                record["finished"] = util.now()
                util.write_json(status_path(data_dir, entry["id"]), record)
                raise
            record["finished"] = util.now()
            util.write_json(status_path(data_dir, entry["id"]), record)
    return record


def status(entry, data_dir, busy=False):
    """The page's view of the project's syncs (the /live field): None without a
    plan_sync config; else {"state": running | ok | error | never, "finished",
    "changes", "skipped", "error"} of the last run (`busy`: a run is queued in
    this process)."""
    if (entry or {}).get("plan_sync") is None:
        return None
    last = util.read_json(status_path(data_dir, entry["id"]), default=None) or {}
    running = busy or not util.lock_is_free(lock_path(data_dir, entry["id"]))
    out = {"state": "running" if running else last.get("state") or "never"}
    for key in ("finished", "changes", "skipped", "error"):
        if key in last:
            out[key] = last[key]
    return out


def spawn(config_path, data_dir, project_id):
    """`review-desk plan sync PROJECT` in a process of its own, not waited for."""
    code = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    command = [sys.executable, "-m", "reviewdesk"] + (["--config", os.path.abspath(config_path)] if config_path else []) + [
        "--data", data_dir, "plan", "sync", project_id, "--quiet"]
    subprocess.Popen(command, cwd=code, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
