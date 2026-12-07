"""Change the status of a plan node from the page.

Nothing here writes a plan file itself: it goes through the plans tool's own
writer (`plans status <status> <id> --plans-dir DIR`, bundled as vendor/plans.py;
`$REVIEW_DESK_PLANS` names another plans executable), which writes the roll-up
of the node's ancestors and refuses a write that breaks the root invariant).
The plan directory is only read here, to find the node and to say what
changed. A plan node's writing-loop status is in its goal data (goaldata.py).
"""
import os
import subprocess
import sys

from . import plantree

# the plans command: $REVIEW_DESK_PLANS, else the bundled copy run by this Python
PLANS = ([os.environ["REVIEW_DESK_PLANS"]] if os.environ.get("REVIEW_DESK_PLANS") else
         [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "plans.py")])
# the plans tool's statuses (STATUS_STYLE in vendor/plans.py)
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
        proc = subprocess.run(PLANS + ["status", status, node, "--plans-dir", plan_dir],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StatusError(500, "the plans tool did not run: {}".format(error))
    if proc.returncode != 0:
        raise StatusError(409, proc.stdout.decode(errors="replace").strip() or "the plans tool refused")
    after = _plan_statuses(plan_dir)
    return [{"id": i, "status": after.get(i, ""), "was": was}
            for i, was in sorted(before.items()) if after.get(i, "") != was]
