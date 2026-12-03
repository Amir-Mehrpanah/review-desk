"""The goal data of a plan node: `<plan dir>/<id>.goal.json` (docs/goal-format.md).

There is one tree, the plan tree. A plan node may have its writing-loop goal
data in the file `<id>.goal.json` next to its plan file `<id>.md` (the same
id). It is format v1: {"version": 1, "node": <id>, "context", "goal" (the
unit's fields, with `status`, the writing-loop status), "rounds" (the angle
rounds), "sentences", "ledger", "revisions", "migrated_from"}. The link
between a paragraph and its node is only the node's `% plan: <id>` marker.

`read` checks a file and `page` keeps what the page shows (the ledger and the
revisions are left out); `attach` puts it on every node of a plan tree as
node["goal"] (None when the node has no goal data, {"error"} when its file is
not format v1 of that node). The desk writes three fields, each under the
file's lock (`.<id>.goal.json.lock` in the plan dir), through a temporary
file and a rename, making a missing file in format v1: `set_status`
(`goal.status`, the writing-loop status), `set_goal` (`goal.goal`, the Goal
tab's takeaway) and `set_angle` (`goal.angle`, the angle chosen on the page).
A plan node's own `status:` front matter is its plan status; neither
overwrites the other.
"""
import json
import os

from . import util

VERSION = 1
SUFFIX = ".goal.json"
GOAL_FIELDS = ("unit", "role", "shape", "goal", "goal_source", "takeaway", "status", "function", "builds_on",
               "prepares", "narrative", "genre", "math", "angle", "requests")
ANGLE_FIELDS = ("id", "round", "label", "axis", "summary", "foregrounds", "gives_up", "rank", "serves_takeaway",
                "variant_of", "change_applied", "desk_id")
ROUND_FIELDS = ("round", "kind", "base", "feedback")
# the writing-loop statuses (docs/store.md of the writing workflows); the page can set them
STATUSES = ("goal-set", "angles-proposed", "variants-requested", "angle-chosen", "plan-checked", "decomposed",
            "scaffolded", "written", "done", "cap", "replan", "scaffold-failed", "critic-failed", "check-failed")


class GoalDataError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def path(plan_dir, node_id):
    return os.path.join(plan_dir, node_id + SUFFIX)


def lock_path(plan_dir, node_id):
    return os.path.join(plan_dir, "." + node_id + SUFFIX + ".lock")


def read(plan_dir, node_id):
    """The node's goal data, or None when it has no goal file. GoalDataError
    (422) when the file is not JSON or not format v1 of this node."""
    name = path(plan_dir, node_id)
    try:
        with open(name, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise GoalDataError(422, "{}: not JSON ({})".format(name, error))
    problem = _problem(data, node_id)
    if problem:
        raise GoalDataError(422, "{}: {}".format(name, problem))
    return data


def _problem(data, node_id):
    if not isinstance(data, dict):
        return "not a JSON object"
    if data.get("version") != VERSION:
        return "version is {!r}, not {}".format(data.get("version"), VERSION)
    if data.get("node") != node_id:
        return "node is {!r}, not {!r} (the file's name)".format(data.get("node"), node_id)
    for key, kind in (("context", dict), ("goal", dict), ("rounds", list), ("sentences", list)):
        if data.get(key) is not None and not isinstance(data[key], kind):
            return "{} is not a JSON {}".format(key, "object" if kind is dict else "list")
    return None


def _fields(item, keys):
    return {k: item[k] for k in keys if item.get(k) is not None}


def page(data):
    """The goal data as the page shows it: {"context", "goal", "rounds",
    "sentences", "migrated_from"}; only the known fields, absent ones left out."""
    goal = _fields(data.get("goal") or {}, GOAL_FIELDS)
    if "requests" in goal:
        raw = goal["requests"] if isinstance(goal["requests"], list) else [goal["requests"]]
        goal["requests"] = [str(r) for r in raw if isinstance(r, (str, int, float)) and str(r).strip()]
    rounds = []
    for r in data.get("rounds") or []:
        if isinstance(r, dict):
            rounds.append(dict(_fields(r, ROUND_FIELDS),
                               angles=[_fields(a, ANGLE_FIELDS) for a in r.get("angles") or [] if isinstance(a, dict)]))
    sentences = [_fields(s, ("id", "position") + GOAL_FIELDS) for s in data.get("sentences") or [] if isinstance(s, dict)]
    return {"context": data.get("context"), "goal": goal, "rounds": rounds, "sentences": sentences,
            "migrated_from": data.get("migrated_from")}


def attach(tree, plan_dir, warn=None):
    """node["goal"] for every node of a plan tree: page(data), None without goal
    data, or {"error": message} for a file that is not format v1 of the node."""
    for node_id, node in tree["nodes"].items():
        try:
            data = read(plan_dir, node_id)
            node["goal"] = page(data) if data is not None else None
        except GoalDataError as error:
            node["goal"] = {"error": error.message}
            if warn:
                warn("goal data skipped: " + error.message)
    return tree


# the loop statuses before an angle is chosen: a choice on the page moves them on to angle-chosen
BEFORE_CHOICE = (None, "", "goal-set", "angles-proposed", "variants-requested")


def blank(node_id):
    """A new goal file of `node_id` in format v1, with nothing in it yet."""
    return {"version": VERSION, "node": node_id, "context": None, "goal": {}, "rounds": [], "sentences": [],
            "ledger": None, "revisions": [], "migrated_from": None}


def _update(plan_dir, node_id, change):
    """Read the node's goal data under its lock (a blank one when it has no file),
    let `change(data, goal)` change `goal` (data["goal"]) in place, write it back."""
    if not plan_dir or not os.path.isdir(plan_dir):
        raise GoalDataError(400, "the project has no plan directory")
    with util.file_lock(lock_path(plan_dir, node_id)):
        data = read(plan_dir, node_id) or blank(node_id)
        goal = dict(data["goal"]) if isinstance(data.get("goal"), dict) else {}
        change(data, goal)
        data["goal"] = goal
        util.write_json(path(plan_dir, node_id), data)
    return data


def set_goal(plan_dir, node_id, text):
    """The Goal tab: the unit's goal (`text`, the takeaway the user wrote; goal_source
    user); every other field is kept. A node with no loop status yet gets one:
    angle-chosen when an angle is chosen, else goal-set. -> the goal fields"""
    text = " ".join(str(text or "").split())
    if not text:
        raise GoalDataError(400, "the goal is empty: write the takeaway, one sentence")
    def change(data, goal):
        goal.update(goal=text, goal_source="user")
        if not goal.get("status"):
            goal["status"] = "angle-chosen" if goal.get("angle") else "goal-set"
    return _update(plan_dir, node_id, change)["goal"]


def set_angle(plan_dir, node_id, proposal, author):
    """The angle chosen on the page for the unit plan:<id> (store.choose_angle), as the
    loop takes a choice (applyChoices of the writing loops): {"chosen": <angle id>} for a
    proposal Claude posted for an angle of the goal data's rounds (its `ref`), not edited
    since; else {"chosen": "user", "text": statement and outline}; with `chosen_by`. With a
    goal, a status before the choice becomes angle-chosen. `proposal` None clears the
    choice (angle-chosen goes back to goal-set). -> the goal fields"""
    def change(data, goal):
        if proposal is None:
            goal.pop("angle", None)
            if goal.get("status") == "angle-chosen":
                goal["status"] = "goal-set"
            return
        ids = {a.get("id") for r in data.get("rounds") or [] if isinstance(r, dict)
               for a in r.get("angles") or [] if isinstance(a, dict)}
        if proposal.get("ref") in ids and proposal.get("author") == "Claude" and not proposal.get("edited_by"):
            goal["angle"] = {"chosen": proposal["ref"], "chosen_by": author}
        else:
            text = proposal["statement"] + ("\n" + proposal["outline"] if proposal.get("outline") else "")
            goal["angle"] = {"chosen": "user", "text": text, "chosen_by": author}
        if goal.get("goal") and goal.get("status") in BEFORE_CHOICE:
            goal["status"] = "angle-chosen"
    return _update(plan_dir, node_id, change)["goal"]


def set_status(plan_dir, node_id, status):
    """Set the node's writing-loop status (goal.status). -> [{"id", "status", "was"}]"""
    if status not in STATUSES:
        raise GoalDataError(400, "unknown status {!r} (one of {})".format(status, ", ".join(STATUSES)))
    if not plan_dir or not os.path.isdir(plan_dir):
        raise GoalDataError(400, "the project has no plan directory")
    with util.file_lock(lock_path(plan_dir, node_id)):
        data = read(plan_dir, node_id)
        if data is None:
            raise GoalDataError(404, "plan node {} has no goal data ({})".format(node_id, node_id + SUFFIX))
        goal = data.get("goal") if isinstance(data.get("goal"), dict) else {}
        was = goal.get("status") or ""
        data["goal"] = dict(goal, status=status)
        util.write_json(path(plan_dir, node_id), data)
    return [{"id": node_id, "status": status, "was": was}]
