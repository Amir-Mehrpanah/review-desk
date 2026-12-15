"""Done paragraphs stay as the reviewer left them: a change by anyone else sends them back to trial.

A paragraph node (a plan node placed by its marker, planmarks.py) in status done
has a fingerprint: the sha256 of its paragraph's text, kept per project in
<data>/review/<project>/done-text.json ({node id: sha256}). The paragraph's text
is its lines from its first prose line to its last (planmarks.scan; displays
inside it included), each line's trailing whitespace dropped.

- A done node without a fingerprint gets one (`check`, `record`).
- A reviewer's own save in the desk editor refreshes the fingerprints of the
  done paragraphs it changed (`refresh_on_desk_save`), so they stay done; the
  reviewer setting a node done again records its text afresh (`record`).
- `check` compares the text of every done node with its fingerprint; on any
  difference (an agent, a writing loop, an editor outside the desk, while the
  desk ran or not) the node is set to trial through statusedit.set_plan_status
  (so the roll-up of its parents is written) and its fingerprint dropped.

Nodes that are not done have no fingerprint. Exact hash comparison only.
"""
import hashlib
import os

from . import planmarks, plantree, statusedit, util

NAME = "done-text.json"


def store_path(data_dir, project):
    return os.path.join(data_dir, "review", util.safe_name(project), NAME)


def _lock_path(data_dir, project):
    return os.path.join(data_dir, "review", util.safe_name(project), ".done-text.lock")


def load(data_dir, project):
    """-> {node id: sha256} ({} when there is no store)."""
    data = util.read_json(store_path(data_dir, project), {})
    return data if isinstance(data, dict) else {}


def save(data_dir, project, store):
    """Write the store whole (temporary file, then rename)."""
    util.write_json(store_path(data_dir, project), dict(sorted(store.items())))


def normalize(text):
    """The paragraph's text with each line's trailing whitespace and the trailing blank lines dropped."""
    return "\n".join(line.rstrip() for line in planmarks.lines_of(text)).rstrip("\n")


def fingerprint(text):
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def paragraphs_of(text, main=False):
    """-> {node id: paragraph text} of one file's text: every marker alone above a
    paragraph (planmarks.scan). A node on several markers or sharing its paragraph
    with another node has no text here."""
    lines = planmarks.lines_of(text)
    paragraphs, markers = planmarks.scan(text, main)
    out, seen = {}, {}
    for mark in markers:
        seen[mark["id"]] = seen.get(mark["id"], 0) + 1
        if mark["paragraph"] is None:
            continue
        para = paragraphs[mark["paragraph"]]
        if len(para["markers"]) == 1:
            out[mark["id"]] = normalize("\n".join(lines[para["line"] - 1:para["end_line"]]))
    return {i: t for i, t in out.items() if seen[i] == 1}


def node_texts(files, read_file, main=None):
    """-> {node id: paragraph text} over the source files (planmarks.Markers.place:
    a node placed at exactly one paragraph)."""
    markers = planmarks.Markers(files, read_file, main)
    texts, out = {}, {}
    for node_id in markers.by_id:
        place = markers.place(node_id)
        if not place or place.get("how") != "marker" or place.get("unwritten"):
            continue
        if place["file"] not in texts:
            texts[place["file"]] = planmarks.lines_of(read_file(place["file"]) or "")
        lines = texts[place["file"]]
        out[node_id] = normalize("\n".join(lines[place["line"] - 1:place["end_line"]]))
    return out


def record(data_dir, project, node_id, text):
    """Fingerprint `text` as the done text of `node_id` (the reviewer set it done in the desk)."""
    with util.file_lock(_lock_path(data_dir, project)):
        store = load(data_dir, project)
        store[node_id] = fingerprint(text)
        save(data_dir, project, store)


def forget(data_dir, project, node_id):
    """Drop the fingerprint of `node_id` (it is not done any more)."""
    with util.file_lock(_lock_path(data_dir, project)):
        store = load(data_dir, project)
        if store.pop(node_id, None) is not None:
            save(data_dir, project, store)


def refresh_on_desk_save(data_dir, project, file_name, old_text, new_text, statuses, main=False):
    """After the reviewer's own desk save of `file_name` from `old_text` (the file on
    disk just before the save) to `new_text`: each done node (`statuses`: {id: status})
    whose paragraph the save changed and whose old paragraph matches its fingerprint
    (or that has none) gets the new text's fingerprint. A done paragraph whose old text
    already differs from its fingerprint was changed by someone else before: it is left
    for `check`. -> [ids refreshed]"""
    old, new = paragraphs_of(old_text, main), paragraphs_of(new_text, main)
    done = [i for i in new if statuses.get(i) == "done" and old.get(i) != new[i]]
    if not done:
        return []
    refreshed = []
    with util.file_lock(_lock_path(data_dir, project)):
        store = load(data_dir, project)
        for node_id in done:
            have = store.get(node_id)
            if have is None or (node_id in old and fingerprint(old[node_id]) == have):
                store[node_id] = fingerprint(new[node_id])
                refreshed.append(node_id)
        if refreshed:
            save(data_dir, project, store)
    return sorted(refreshed)


def check(data_dir, project, plan_dir, files, read_file, main=None, statuses=None):
    """Compare every done node's paragraph text with its fingerprint. A mismatch:
    the node is set to trial (statusedit.set_plan_status) and its fingerprint dropped;
    a done node without one gets one; fingerprints of nodes not done are dropped.
    A done node whose paragraph is not found (no marker, a conflict, not written)
    is left as it is. `statuses`: {id: status}, else read from `plan_dir`.
    -> [ids set to trial]"""
    if statuses is None:
        statuses = {i: n.get("status") or "" for i, n in plantree.load(plan_dir)["nodes"].items()}
    texts = node_texts(files, read_file, main)
    flipped = []
    with util.file_lock(_lock_path(data_dir, project)):
        store = load(data_dir, project)
        changed = False
        for node_id in [i for i in store if statuses.get(i) != "done"]:
            del store[node_id]
            changed = True
        try:
            for node_id in sorted(i for i, s in statuses.items() if s == "done" and i in texts):
                now = fingerprint(texts[node_id])
                have = store.get(node_id)
                if have is None:
                    store[node_id] = now
                    changed = True
                elif have != now:
                    statusedit.set_plan_status(plan_dir, node_id, "trial")
                    del store[node_id]
                    changed = True
                    flipped.append(node_id)
        finally:                    # what was done is kept even when a status write fails
            if changed:
                save(data_dir, project, store)
    return flipped
