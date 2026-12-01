"""Change the status of a plan node or a goal-tree node from the page.

Nothing here writes a plan or store file itself: a plan node goes through the
plans tool's own writer (`plans status <status> <id> --plans-dir DIR`, which
writes the roll-up of the node's ancestors and refuses a write that breaks the
root invariant), a goal-tree node through the writing workflows' store tool
(`wfstore.py apply STORE OPSFILE SHA256` with one op). The plan directory and
the tree are only read here, to find the node and to say what changed.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

from . import goals, plantree

PLANS = os.environ.get("REVIEW_DESK_PLANS") or os.path.expanduser("~/.local/bin/plans")
WFSTORE = os.environ.get("REVIEW_DESK_WFSTORE") or os.path.expanduser(
    "~/.claude/skills/orchestrator/workflows/wfstore.py")
# the plans tool's statuses (STATUS_STYLE in ~/.claude/tools/plantree.py)
PLAN_STATUSES = ("live", "trial", "done", "stale", "draft", "backlog", "redo")


class StatusError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def _plan_statuses(plan_dir):
    return {i: n.get("status") or "" for i, n in plantree.load(plan_dir)["nodes"].items()}


def set_plan_status(plan_dir, node, status):
    """-> [{"id", "status", "was"}]: the node and every ancestor the roll-up changed."""
    if status not in PLAN_STATUSES:
        raise StatusError(400, "unknown status {!r} (one of {})".format(status, ", ".join(PLAN_STATUSES)))
    if not plan_dir or not os.path.isdir(plan_dir):
        raise StatusError(400, "the project has no plan directory")
    before = _plan_statuses(plan_dir)
    if node not in before:
        raise StatusError(404, "no plan node {}".format(node))
    try:
        proc = subprocess.run([PLANS, "status", status, node, "--plans-dir", plan_dir],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StatusError(500, "the plans tool did not run: {}".format(error))
    if proc.returncode != 0:
        raise StatusError(409, proc.stdout.decode(errors="replace").strip() or "the plans tool refused")
    after = _plan_statuses(plan_dir)
    return [{"id": i, "status": after.get(i, ""), "was": was}
            for i, was in sorted(before.items()) if after.get(i, "") != was]


def _find(node, wanted):
    if not isinstance(node, dict):
        return None
    if node.get("id") == wanted:
        return node
    for child in node.get("children") or []:
        found = _find(child, wanted)
        if found:
            return found
    return None


def set_goal_status(writing_root, doc, node, status):
    """-> [{"doc", "id", "status", "was"}] for the one node (goal trees have no roll-up)."""
    if status not in goals.STATUSES:
        raise StatusError(400, "unknown status {!r} (one of {})".format(status, ", ".join(goals.STATUSES)))
    trees = dict(goals.find_trees(writing_root))
    if doc not in trees:
        raise StatusError(404, "no goal tree {}".format(doc))
    with open(trees[doc], encoding="utf-8") as handle:
        tree = json.load(handle)
    found = _find(tree.get("root"), node)
    if found:
        data = {k: v for k, v in found.items() if k != "children"}
        if "children" in found:
            data["children"] = [c["id"] for c in found["children"] or []]
        was = data.get("status") or ""
        op = {"op": "node", "id": node, "data": dict(data, status=status)}
    else:
        revisions = tree.get("revisions") or {}
        key = next((k for k, r in revisions.items() if isinstance(r, dict) and r.get("id") == node), None)
        if key is None:
            raise StatusError(404, "no node {} in goal tree {}".format(node, doc))
        was = revisions[key].get("status") or ""
        op = {"op": "top", "key": "revisions", "value": dict(revisions, **{key: dict(revisions[key], status=status)})}
    raw = (json.dumps(op, ensure_ascii=False) + "\n").encode("utf-8")
    handle, ops = tempfile.mkstemp(prefix="rd-status-", suffix=".jsonl")
    with os.fdopen(handle, "wb") as out:
        out.write(raw)
    try:
        proc = subprocess.run([sys.executable, WFSTORE, "apply", os.path.dirname(trees[doc]), ops,
                               hashlib.sha256(raw).hexdigest()],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StatusError(500, "the store tool did not run: {}".format(error))
    finally:
        if os.path.exists(ops):
            os.unlink(ops)
    if proc.returncode != 0:
        raise StatusError(409, proc.stdout.decode(errors="replace").strip() or "the store tool refused")
    return [{"doc": doc, "id": node, "status": status, "was": was}]
