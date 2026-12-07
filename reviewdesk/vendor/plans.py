#!/usr/bin/env python3
"""Render the hierarchical plan tree held in ~/.claude/plans/.

The tree is *derived*, never hand-maintained: each plan file declares only its
own `parent` and `status` in frontmatter, so a root is simply a plan with no
parent and several roots can coexist. Nothing has to be kept in sync by hand,
which is the whole point -- a hand-written index silently rots.

Frontmatter (between `---` fences, at the top of the file):

    plan:         id, conventionally the filename stem   (required)
    project:      groups roots into separate trees       (required)
    parent:       another plan's id; omit for a root
    progress_for: marks this file as a plan's progress report, not a node
    status:       live | trial | done | stale | draft | backlog | redo
    order:        sort key among siblings (default 0); on a root it orders the
                  roots of its project and positions the project too, which sorts
                  by the lowest `order:` among its roots
    title:        human-readable name (defaults to `plan`)
    note:         short qualifier shown beside the status
    continues:    this plan carries on a sibling that ran out of session, rather
                  than decomposing it -- so depth only ever means real structure
    cwd:          directory `plans tui` starts a session for this plan in
    last_attempt: `fail` holds the node out of a step loop until a planner or the
                  user deletes the key; `plans record` sets and removes it
    workflow:     the saved workflow (`<name>.js` in `<cwd>/.claude/workflows/` or
                  `~/.claude/workflows/`) that runs this node's runnable children

Two keys hold a list rather than one value, written as a YAML block list -- a
bare `key:` line, then one indented `- item` line per entry:

    check:
      - PreToolUse:Bash scripts/no_track.sh
      - 'Stop scripts/finish.sh --why "a: b"'
    prose_only:
      - 'needs a human eye -- the plot reads as intended'

    check:        a rule enforced by code: `<event> <command...>`, the event one
                  of Claude Code's hook names (`PreToolUse:<Tool>`,
                  `PostToolUse:<Tool>`, `Stop`, `SubagentStop`) or `git:pre-push`
                  or `manual`; the command runs in the plan's `cwd:`
    prose_only:   a rule that cannot be coded: `<why not> -- <the rule>`

Single-quote an item that contains `: ` or ` #`, as YAML would need; `''` inside
the quotes is one `'`. `plans check` validates both keys (see `planrules.py`).
"""

import argparse
import os
import re
import sys


def claude_dir():
    """Claude Code's configuration directory: `CLAUDE_CONFIG_DIR` when it is set,
    `~/.claude` when it is not.

    Every path this tool keeps hangs off this one call rather than off its own
    `~/.claude/...` literal, so a machine that moves the configuration directory
    moves the whole tool with it instead of being split in half -- plans read
    from one place, the state that indexes them written to another."""
    return os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")


PLANS_DIR = os.path.join(claude_dir(), "plans")


def default_plans_dir():
    """What a bare `plans` reads: `PLANS_DIR` from the environment when it names a
    directory, the whole plans directory when it does not.

    This is how a *session* is fenced to one project. The SessionStart hook scopes
    what a session is handed, but an agent spawned inside it runs `plans` for
    itself, and a bare `plans` used to print every project -- 97 lines against 29,
    of which two thirds are another project's plans the agent will never touch.
    A directory's own `.claude/settings.json` sets the variable, so the fence is a
    static marker in the directory rather than a rule this tool derives from the
    working directory, which is the same shape the SessionStart hook already uses
    and the reason cwd-based selection stayed declined.

    A fence, not a wall: an agent asked outright to look at another project passes
    `--plans-dir` and gets the whole tree back. Deliberately *not* `plantui`'s
    default -- the instance argument, `-n` and `key_runner`'s "is this the default
    tree?" test all compare against `PLANS_DIR` itself, and a default that moved
    with the environment would bake a tree into a tmux binding that outlives the
    process that set it."""
    named = os.environ.get("PLANS_DIR")
    if not named:
        return PLANS_DIR
    return os.path.expanduser(os.path.expandvars(named))

STATUS_STYLE = {
    "live": ("●", "1;32"),   # filled circle, bright green
    "trial": ("◐", "38;5;208"),  # half-filled circle, 256-colour orange -- raw ANSI,
                                  # not curses, so it is never gated by a pane's
                                  # conservative TERM the way `plantui.py`'s is; the
                                  # agent believes it is done, a person has not
                                  # confirmed it yet
    "done": ("✓", "2"),      # check, dim
    "stale": ("✗", "31"),    # cross, red
    "draft": ("○", "33"),    # hollow circle, yellow
    "backlog": ("◇", "36"),  # hollow diamond, cyan -- written, but no session yet
    "redo": ("↻", "1;34"),   # cycle arrow, bright blue
}
UNKNOWN_STYLE = ("?", "35")
KEYS = ("plan", "project", "parent", "progress_for", "status", "order", "title", "note",
        "continues", "cwd", "last_attempt", "workflow")
# The keys whose value is a list of strings rather than one string. Disjoint from
# `KEYS` on purpose: everything that reads a plan by a `KEYS` name keeps getting a
# string, and only `planrules` -- which asks for these by name -- ever meets a list.
LIST_KEYS = ("check", "prose_only", "watch", "roles", "round")
LIST_ITEM = re.compile(r"^[ \t]+-[ \t]+(.*)$")


def list_item(text):
    """One block-list item's value: single quotes stripped with `''` read as `'`,
    YAML's own escape, and anything else verbatim. No double-quote form -- the
    single-quoted one already covers the two things a bare item cannot hold, `: `
    and ` #`, and a second quoting syntax would be a second thing to get wrong."""
    text = text.rstrip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    return text


def parse_frontmatter(path):
    """The subset of YAML we need: `key: value` lines between two `---` fences,
    plus block lists under the `LIST_KEYS`.

    Every `KEYS` key is one string, and a repeated one is last-wins. A list key
    is a bare `check:` / `prose_only:` line followed by indented `- item` lines,
    collected in order into `fields[key]`; a second block for the same key adds
    to the same list. An item line is recognised *before* the `key: value`
    partition, because an item such as `PreToolUse:Bash x` holds a colon and
    would otherwise read as a key named `- PreToolUse`. The first line that is
    not an item ends the list and is read as usual.

    A block list under any other key is ignored, which is what it always was:
    the bare `key:` line is read as before and its `- item` lines name no key in
    `KEYS`. That keeps a tree with no rule keys parsing byte-for-byte the same.

    `check: Stop foo.sh` -- a list key given an inline value -- is not a form.
    Rather than guess, the key is recorded in `fields["inline_rule_keys"]`, no
    rule is added, and `plans check` says so. The parser itself never raises on
    any of this: a malformed rule is drift to report, not a file to refuse."""
    fields = {}
    listing = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        first = handle.readline()
        if first.strip() != "---":
            return None
        for line in handle:
            if line.strip() == "---":
                return fields
            if listing is not None:
                item = LIST_ITEM.match(line.rstrip("\r\n"))
                if item:
                    fields[listing].append(list_item(item.group(1)))
                    continue
                listing = None
            key, separator, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if separator and key in LIST_KEYS:
                if value:
                    fields.setdefault("inline_rule_keys", []).append(key)
                else:
                    fields.setdefault(key, [])
                    listing = key
            elif separator and key in KEYS:
                fields[key] = value
    return None


def project_dir(plans_dir, project):
    """Where this project's plan files belong in this tree.

    A tree is either the plans directory, holding a directory per project, or one
    of those directories opened on its own. So this is the subdirectory named for
    the project when there is one, and the tree itself when there is not -- which
    also covers a tree whose files are still flat."""
    if project:
        named = os.path.join(plans_dir, project)
        if os.path.isdir(named):
            return named
    return plans_dir


def plan_files(plans_dir):
    """Every plan file in a tree: the directory's own, then one level down.

    A tree is either the plans directory -- every project at once, which is what
    a bare `plaude` means -- or one project's directory inside it. Loading the
    parent therefore has to reach into the children, and loading a child reaches
    only its own files: the same walk from a different starting point, which is
    why an instance needs no loader of its own.

    Exactly one level. A dot-directory is a tree's own furniture -- `.trash`,
    `.plaude` -- and anything deeper is not addressable as a tree, so neither is
    offered as plans.

    `file` stays the bare filename rather than the path relative to the tree: it
    is what a trashed copy is named after and what a plan's reports are keyed by,
    and neither wants a directory in it. `path` is what says where the file is."""
    for name in sorted(os.listdir(plans_dir)):
        path = os.path.join(plans_dir, name)
        if name.endswith(".md"):
            yield path, name
        elif not name.startswith(".") and os.path.isdir(path):
            for inner in sorted(os.listdir(path)):
                if inner.endswith(".md"):
                    yield os.path.join(path, inner), inner


def load(plans_dir):
    plans, progress, unmarked = {}, {}, []
    for path, name in plan_files(plans_dir):
        fields = parse_frontmatter(path)
        if fields is None or "plan" not in fields:
            unmarked.append(name)
            continue
        fields["path"] = path
        fields["file"] = name
        if "progress_for" in fields:
            progress.setdefault(fields["progress_for"], []).append(fields)
        else:
            shadowed = plans.get(fields["plan"])
            if shadowed is not None:
                # Several directories can now feed one tree, and the plan id is
                # the handle everything else addresses a plan by -- so a repeated
                # id does not merely draw a row twice, it hides one file behind
                # another. `check` is where that gets said out loud.
                fields["shadows"] = shadowed["path"]
            plans[fields["plan"]] = fields
    return plans, progress, unmarked


def children_of(plans):
    children = {}
    for plan in plans.values():
        children.setdefault(plan.get("parent") or None, []).append(plan)
    for siblings in children.values():
        siblings.sort(key=lambda p: (int(p.get("order") or 0), p["plan"]))
    return children


def roots_of(plans):
    """A plan with no parent -- or one whose parent is missing, since an orphan is
    exactly what you most need to see; `check` calls that one an unknown parent.

    A project sorts by its first root, so a root's `order:` positions the whole
    project and a project's roots always stay contiguous."""
    roots = [p for p in plans.values() if not p.get("parent") or p["parent"] not in plans]
    first = {}
    for plan in roots:
        project, order = plan.get("project") or "", int(plan.get("order") or 0)
        first[project] = min(order, first.get(project, order))
    roots.sort(key=lambda p: (first[p.get("project") or ""], p.get("project") or "",
                              int(p.get("order") or 0), p["plan"]))
    return roots


def set_field(path, key, value):
    """Rewrites one frontmatter key in place, adding it if the file lacks it."""
    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("no frontmatter: " + path)
    replacement = "{}: {}\n".format(key, value)
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            lines.insert(i, replacement)
            break
        head, separator, _ = lines[i].partition(":")
        if separator and head.strip() == key:
            lines[i] = replacement
            break
    else:
        raise ValueError("unterminated frontmatter: " + path)
    with open(path, "w", encoding="utf-8") as handle:
        handle.writelines(lines)


UNFINISHED = ("live", "trial", "backlog")


def root_status_problems(plans):
    """Drift lines for roots that are `backlog` or `done` above a descendant that is
    `live`, `trial` or `backlog` -- a pure function of the tree, so `check` and every
    status writer can ask it of the tree as it would be after a write. Roots only
    (no `parent:`, or a parent that is missing); inner nodes are not covered, and
    progress records are not in `plans` so they are not descendants."""
    children = children_of(plans)
    out = []
    for root in roots_of(plans):
        if root.get("status") not in ("backlog", "done"):
            continue
        found, seen, stack = [], {root["plan"]}, list(children.get(root["plan"], []))
        while stack:
            node = stack.pop()
            if node["plan"] in seen:
                continue
            seen.add(node["plan"])
            if node.get("status") in UNFINISHED:
                found.append(node)
            stack.extend(children.get(node["plan"], []))
        if found:
            found.sort(key=lambda p: p["plan"])
            out.append("  root {} above unfinished work: {} -> {}".format(
                root.get("status"), root["file"],
                ", ".join("{} ({})".format(n["plan"], n.get("status")) for n in found)))
    return out


def rollup_rule(statuses, own):
    """The status the roll-up gives a node whose children have `statuses`, in this
    order: any `live` -> `live`; any `trial` -> `trial`; all `done` -> `done`; all
    `stale` -> `stale`; all `backlog` -> `backlog`; otherwise the node's own written
    status `own`. Nothing else -- mixed done and stale keeps."""
    if not statuses:
        return own
    for status in ("live", "trial"):
        if status in statuses:
            return status
    for status in ("done", "stale", "backlog"):
        if all(s == status for s in statuses):
            return status
    return own


def rolled_up(plans):
    """`{id: status}` with the roll-up applied bottom-up, so a deep change reaches
    every ancestor. A pure function of the tree. Inner nodes only: a root (no
    `parent:`, or a missing parent) keeps its written status, as does a leaf.
    Progress records are not in `plans`, so they are never children. A parent
    cycle cannot recurse forever: a node met again on its own path keeps its
    written status."""
    children = children_of(plans)
    memo, path = {}, set()

    def visit(plan_id):
        if plan_id in memo:
            return memo[plan_id]
        plan = plans[plan_id]
        own = plan.get("status")
        if plan_id in path:
            return own
        kids = children.get(plan_id, [])
        if not kids or plan.get("parent") not in plans:
            memo[plan_id] = own
            return own
        path.add(plan_id)
        memo[plan_id] = rollup_rule([visit(kid["plan"]) for kid in kids], own)
        path.discard(plan_id)
        return memo[plan_id]

    return {plan_id: visit(plan_id) for plan_id in sorted(plans)}


def rollup_changes(plans, only=None):
    """`[(id, written, rolled)]`, sorted by id, for every inner node whose written
    status differs from the roll-up -- or, given `only`, for those ids alone."""
    rolled = rolled_up(plans)
    ids = sorted(plans) if only is None else sorted(set(only) & set(plans))
    return [(i, plans[i].get("status"), rolled[i]) for i in ids
            if rolled[i] != plans[i].get("status")]


def ancestors(plans, ids):
    """Every ancestor id of `ids` in `plans` (not the ids themselves, unless one is
    another's ancestor); stops at a root, a missing parent or a cycle."""
    out = set()
    for plan_id in ids:
        seen = {plan_id}
        parent = plans.get(plan_id, {}).get("parent")
        while parent in plans and parent not in seen:
            seen.add(parent)
            out.add(parent)
            parent = plans[parent].get("parent")
    return out


def with_rollup(plans, ids):
    """`(after, changes)`: `plans` with the roll-up applied to the ancestors of
    `ids`, and the `(id, written, rolled)` changes that took. What every status
    writer writes after its own ids."""
    changes = rollup_changes(plans, ancestors(plans, ids))
    after = dict(plans)
    for plan_id, _, status in changes:
        after[plan_id] = dict(after[plan_id], status=status)
    return after, changes


def write_rollup(plans, changes):
    """Writes each `(id, written, rolled)` change's `status:` through `set_field`,
    leaving every other frontmatter line as it was."""
    for plan_id, _, status in changes:
        set_field(plans[plan_id]["path"], "status", status)


def status_write_problems(plans, plan_id, status):
    """What `root_status_problems` would report if `plan_id` were set to `status`,
    with the roll-up applied to its ancestors, minus what it already reports now --
    so a write is refused only for a breakage
    it causes, and a tree already in breach can still be repaired. Empty when
    `plan_id` is not in `plans`."""
    if plan_id not in plans:
        return []
    after = dict(plans)
    after[plan_id] = dict(plans[plan_id], status=status)
    after = with_rollup(after, [plan_id])[0]
    before = set(root_status_problems(plans))
    return [line for line in root_status_problems(after) if line not in before]


def set_status(plans, plan, status):
    """`set_field(path, "status", ...)` for a node, refusing -- with ValueError
    naming the root, its status and the offending descendants -- a write that would
    leave a root `backlog` or `done` above live, trial or backlog work, then writes
    the roll-up of the node's ancestors (`rolled_up`). A progress record
    (`progress_for:`) is no part of the tree and is written unchecked."""
    if "progress_for" not in plan:
        problems = status_write_problems(plans, plan["plan"], status)
        if problems:
            raise ValueError("refused: setting {} to {} -- {}".format(
                plan["plan"], status, "; ".join(l.strip() for l in problems)))
    set_field(plan["path"], "status", status)
    if "progress_for" not in plan:
        after = dict(plans)
        after[plan["plan"]] = dict(plan, status=status)
        write_rollup(plans, with_rollup(after, [plan["plan"]])[1])


def set_statuses(plans, status, ids):
    """`plans status`: `set_status` for every id, all checked before any is written.
    Each id is checked against the tree as the ones before it would leave it, so the
    root-status invariant holds for the whole batch. The roll-up of every written id's
    ancestors is written in the same call. Returns the refusal lines (nothing
    written) or []."""
    if status not in STATUS_STYLE:
        return ["unknown status: {} (one of {})".format(status, ", ".join(sorted(STATUS_STYLE)))]
    if not ids:
        return ["usage: plans status <status> <id>..."]
    refusals = [ "unknown plan: {}".format(i) for i in ids if i not in plans]
    if refusals:
        return refusals
    trial = dict(plans)
    for plan_id in ids:
        problems = status_write_problems(trial, plan_id, status)
        if problems:
            return ["refused: setting {} to {} -- {}".format(
                plan_id, status, "; ".join(l.strip() for l in problems))]
        trial[plan_id] = dict(trial[plan_id], status=status)
    for plan_id in ids:
        set_field(plans[plan_id]["path"], "status", status)
    write_rollup(plans, with_rollup(trial, ids)[1])
    return []


def paint(text, code, color):
    return "\033[{}m{}\033[0m".format(code, text) if color else text


def connector(is_last, depth):
    """The rail drawn to the left of a plan's glyph: a tee for a middle child, an
    elbow for the last one, nothing for a root.

    A continuation is drawn as exactly what it is -- an ordinary sibling. It used
    to get a `↳`, which cost three rules (this one, the inset in `child_prefix`,
    and a suppressed blank line between root blocks) to mark a relationship the
    tree cannot really show: what a continuation continues may be a whole subtree
    away, and nothing keeps the two adjacent but a hand-set `order:`. The
    `continues:` field stays and is still load-bearing -- `check` reads it for the
    sibling rule and the hand-off reads it to know which new plan carries the work
    -- but it is a fact about the plans, not a shape in the rail.

    `plantui` draws the same tree and calls this rather than keeping its own copy:
    the two views disagreeing about the tree's shape is a bug this project has
    already fixed once, in `roots_of`."""
    if depth == 0:
        return ""
    return "└─ " if is_last else "├─ "


def child_prefix(prefix, is_last, depth):
    """What a plan's children hang their own connectors off: the rail runs on past
    a middle child and stops at the last one. A root's children start flush,
    because the root's own glyph is at column 0."""
    if depth == 0:
        return prefix
    return prefix + ("   " if is_last else "│  ")


def render(plan, children, progress, prefix, is_last, out, color, depth):
    glyph, code = STATUS_STYLE.get(plan.get("status", ""), UNKNOWN_STYLE)
    label = plan.get("title") or plan["plan"]
    status = plan.get("status", "?")
    if plan.get("note"):
        status += " · " + plan["note"]
    reports = progress.get(plan["plan"], [])
    if reports:
        status += " · +{} progress".format(len(reports))
    line = "{}{}{} {}".format(
        prefix, connector(is_last, depth), paint(glyph, code, color), label)
    out.append("{}  {}".format(line.ljust(58), paint(status, code, color)))
    kids = children.get(plan["plan"], [])
    kid_prefix = child_prefix(prefix, is_last, depth)
    for i, kid in enumerate(kids):
        render(kid, children, progress, kid_prefix, i == len(kids) - 1, out, color, depth + 1)


def prune(plans, keep):
    """Keeps every plan whose subtree contains a kept node, so ancestors stay visible."""
    children = children_of(plans)
    kept = set()

    def visit(plan):
        # Materialized on purpose: `any(...)` over a generator short-circuits and
        # would leave every sibling after the first survivor unvisited.
        survives = any([visit(kid) for kid in children.get(plan["plan"], [])])
        survives = survives or keep(plan)
        if survives:
            kept.add(plan["plan"])
        return survives

    for root in roots_of(plans):
        visit(root)
    return {name: plan for name, plan in plans.items() if name in kept}


RUNNABLE_STATUSES = ("backlog", "live", "redo")


def runnable_children(plans, plan_id):
    """The direct children of `plan_id` a workflow would run: backlog, live or redo
    and not held by `last_attempt: fail`. One rule for `plans check` and the seed."""
    return [child for child in children_of(plans).get(plan_id, [])
            if child.get("status") in RUNNABLE_STATUSES
            and child.get("last_attempt") != "fail"]


def workflow_problems(plans):
    """Drift lines for the `workflow: <name>` key: the name must be a bare name that
    resolves to `<name>.js` under `<cwd>/.claude/workflows/` or
    `<claude dir>/workflows/`, and the node must have a runnable child (a direct
    child that is backlog, live or redo and not held by `last_attempt: fail`),
    since the workflow runs that parent's children. A node whose children are all
    `done` is the finished state of a loop, not drift; a node with no children, or
    whose remainder is held or not done, is still reported."""
    out = []
    for plan in sorted(plans.values(), key=lambda p: p["plan"]):
        if "workflow" not in plan:
            continue
        name = plan["workflow"]
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name):
            out.append("  unknown workflow: {} -> {!r}".format(plan["file"], name))
        else:
            homes = [os.path.join(claude_dir(), "workflows")]
            if plan.get("cwd"):
                homes.insert(0, os.path.join(
                    os.path.expanduser(plan["cwd"]), ".claude", "workflows"))
            if not any(os.path.isfile(os.path.join(home, name + ".js")) for home in homes):
                out.append("  unresolved workflow: {} -> {}".format(plan["file"], name))
        kids = children_of(plans).get(plan["plan"], [])
        if not runnable_children(plans, plan["plan"]) and not (
                kids and all(kid.get("status") == "done" for kid in kids)):
            out.append("  workflow on a node with no runnable children: {}".format(plan["file"]))
    return out


def check(plans, progress, unmarked, out):
    ids = set(plans)
    for plan in sorted(plans.values(), key=lambda p: p["plan"]):
        parent = plan.get("parent")
        if parent and parent not in ids:
            out.append("  unknown parent: {} -> {}".format(plan["file"], parent))
        if "shadows" in plan:
            out.append("  duplicate plan id: {} hides {}".format(
                plan["path"], plan["shadows"]))
        if plan.get("status") not in STATUS_STYLE:
            out.append("  unknown status: {} -> {!r}".format(plan["file"], plan.get("status")))
        # `last_attempt:` is a hold on a node still open to work; `plans record`
        # writes `fail` and nothing else, and a closed node cannot be held.
        if "last_attempt" in plan:
            if plan["last_attempt"] != "fail":
                out.append("  unknown last_attempt: {} -> {!r}".format(
                    plan["file"], plan["last_attempt"]))
            elif plan.get("status") in ("done", "stale"):
                out.append("  last_attempt on a {} node: {}".format(plan["status"], plan["file"]))
        # A continuation carries on the same goal, so it must sit beside what it
        # continues; a deeper one would be depth standing in for elapsed sessions.
        carries = plan.get("continues")
        if carries and carries not in ids:
            out.append("  unknown continues: {} -> {}".format(plan["file"], carries))
        elif carries and plans[carries].get("parent") != parent:
            out.append("  continuation is not a sibling: {} -> {}".format(plan["file"], carries))
    for target, reports in sorted(progress.items()):
        if target not in ids:
            for report in reports:
                out.append("  orphan progress report: {} -> {}".format(report["file"], target))
    for name in unmarked:
        out.append("  no frontmatter: {}".format(name))
    # A cycle leaves its members unreachable from any root.
    children = children_of(plans)
    seen = set()
    stack = list(roots_of(plans))
    while stack:
        plan = stack.pop()
        if plan["plan"] in seen:
            continue
        seen.add(plan["plan"])
        stack.extend(children.get(plan["plan"], []))
    for name in sorted(ids - seen):
        out.append("  unreachable (parent cycle?): {}".format(plans[name]["file"]))
    out.extend(root_status_problems(plans))
    out.extend("  rollup: {} is {}, children say {}".format(plans[i]["file"], old, new)
               for i, old, new in rollup_changes(plans))
    out.extend(workflow_problems(plans))
    # Rules are validated in their own module, loaded only when some plan carries
    # one, so a tree without rules -- every tree until it opts in -- reads exactly
    # as it did and pays nothing for the feature.
    if any(key in plan for plan in plans.values()
           for key in LIST_KEYS + ("inline_rule_keys",)):
        import planrules
        out.extend(planrules.validate(plans))
        out.extend(planrules.unrouted(plans))
    if any("watch" in plan for plan in plans.values()):
        import planwatch
        out.extend(planwatch.validate(plans))
    if any("roles" in plan for plan in plans.values()):
        import planroles
        out.extend(planroles.validate(plans))
    if any("round" in plan for plan in plans.values()):
        import planround
        out.extend(planround.validate(plans))
    return out


def refuse(message):
    """`message` on stderr and exit 2, the code a hook reads as "block"."""
    sys.stderr.write(message + "\n")
    sys.exit(2)


def main():
    # Before argparse: probe wrappers take a trailing `-- <command>` that
    # `parse_known_args` would mangle.
    # Global options may precede the word (`plans --plans-dir D round table ...`): find the first
    # non-option argument, and hand the options to the subcommand after it.
    argv = sys.argv[1:]
    first = 0
    while first < len(argv) and argv[first].startswith("-"):
        first += 2 if argv[first] in ("--plans-dir", "--project", "--cwd", "--color", "--timeout", "--after", "--note") else 1
    word = argv[first] if first < len(argv) else None
    if word in ("probe", "round", "init"):
        opts, rest = argv[:first], argv[first + 1:]
        if word == "probe":
            # probes read the tree from PLANS_DIR and take a trailing `-- <command>`
            import planprobes
            if "--plans-dir" in opts and opts.index("--plans-dir") + 1 < len(opts):
                os.environ["PLANS_DIR"] = opts[opts.index("--plans-dir") + 1]
            return planprobes.main(rest)
        if word == "round":
            import planround
            # only `round table` reads a plans dir; `round lint` takes a script path alone
            return planround.main(rest + (opts if rest[:1] == ["table"] else []))
        import planinit
        return planinit.main(rest + opts)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", default="tree",
                        choices=("tree", "path", "check", "tui", "doctor", "gate", "route", "event", "wait", "watch", "roles",
                                 "record", "status", "rollup"))
    parser.add_argument("target", nargs="?", help="plan id, for `path`; event, for `gate`; KIND, for `event`")
    parser.add_argument("--project", help="show only this project's roots")
    parser.add_argument("--live", action="store_true",
                        help="only unfinished nodes (live, redo) and their ancestors; "
                             "`record`: a finished, passed step leaves the node live")
    parser.add_argument("--stale", action="store_true", help="only stale nodes and their ancestors")
    parser.add_argument("--done", action="store_true",
                        help="`record`: a finished, passed step is done")
    parser.add_argument("--trial", action="store_true",
                        help="`record`: a finished, passed step is a trial")
    parser.add_argument("--no-hold", action="store_true",
                        help="`record`: on a failed verdict, set no `last_attempt:` hold")
    parser.add_argument("--note", help="`record`: set the node's `note:` in the same write")
    parser.add_argument("--dry-run", action="store_true",
                        help="`rollup`: print the changes without writing them")
    parser.add_argument("--plans-dir", default=default_plans_dir())
    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    parser.add_argument("--cwd", help="`gate`: only plans whose cwd: is this directory")
    parser.add_argument("--timeout", type=float, default=None,
                        help="`gate`: seconds each check may take (default 20); "
                             "`wait`: seconds to wait for an event (default 540); "
                             "`watch`: seconds each sampled gate check may take (default 20)")
    parser.add_argument("--after", type=int, help="`wait`: the last event line already seen")
    parser.add_argument("--no-watch", action="store_true",
                        help="`wait`: scan only, without first ensuring the watch is running")
    parser.add_argument("--json", action="store_true", help="`roles`: print JSON")
    parser.add_argument("--round", help="`roles`: agents and tokens per role of this round id")
    parser.add_argument("--ensure", action="store_true", help="`watch`: start the watch unless one runs")
    parser.add_argument("--run", action="store_true", help="`watch`: be the watch (holds the lock)")
    parser.add_argument("--stop", action="store_true", help="`watch`: stop the running watch")
    parser.add_argument("--interval", type=float, help="`watch`: seconds between samples (default 15)")
    parser.add_argument("--lifetime", type=float,
                        help="`watch`: stop this many seconds after the last --ensure (default 3600)")
    # `gate` alone takes trailing arguments, and ignores them: git hands a
    # `pre-push` hook the remote's name and URL, and the hook passes them on as
    # git hooks do. Anything else is refused exactly as `parse_args` would.
    args, extra = parser.parse_known_args()
    if extra and args.command not in ("gate", "event", "status"):
        parser.error("unrecognized arguments: " + " ".join(extra))

    color = args.color == "always" or (args.color == "auto" and sys.stdout.isatty())

    # `event` takes the rest of its words as the detail; `gate` ignores them.
    # argparse hands the positionals out before an option it meets first, so
    # `event --project X KIND` leaves KIND in `extra`.
    if args.command == "event" and not args.target and extra:
        args.target, extra = extra[0], extra[1:]
    if args.command == "event" and not args.target:
        refuse("usage: plans event KIND [detail...]")
    if args.command == "wait" and args.after is None:
        refuse("usage: plans wait --after N [--timeout S]")
    modes = [m for m in ("ensure", "run", "stop") if getattr(args, m)]
    if args.command == "watch" and len(modes) != 1:
        refuse("usage: plans watch --ensure | --run | --stop")
    if args.command in ("event", "wait", "watch"):
        if not os.path.isdir(args.plans_dir):
            refuse("no plans directory: {}".format(args.plans_dir))
        import planwatch
        plans = load(args.plans_dir)[0]
        if args.command == "event":
            return planwatch.event(plans, args.plans_dir, args.project, args.target,
                                   " ".join(extra))
        if args.command == "watch":
            return planwatch.watch(plans, args.plans_dir, args.project, modes[0],
                                   args.interval, args.lifetime, args.timeout)
        timeout = planwatch.WAIT_TIMEOUT if args.timeout is None else args.timeout
        return planwatch.wait(plans, args.plans_dir, args.project, args.after, timeout,
                              not args.no_watch)

    # Before the directory guard on purpose: a missing plans directory is one of
    # the things `doctor` is asked to report, and a command that diagnoses an
    # install must not be the one command an incomplete install cannot run.
    if args.command == "doctor":
        import plandoctor
        return plandoctor.report(args.plans_dir, color)

    # Also before the guard, and every refusal here exits 2: `gate` runs as a
    # hook, where 2 is the code that blocks, and a gate that cannot tell whether
    # the rules hold -- a misspelt event, a missing tree -- must not wave the
    # action through. Fail closed.
    if args.command == "gate":
        import planrules
        if not args.target:
            refuse("usage: plans gate <event>")
        if not planrules.known_event(args.target):
            refuse("unknown event: {}".format(args.target))
        if not os.path.isdir(args.plans_dir):
            refuse("no plans directory: {}".format(args.plans_dir))
        stdin = sys.stdin
        data = b"" if stdin is None or stdin.isatty() else stdin.buffer.read()
        plans = load(args.plans_dir)[0]
        sys.exit(planrules.gate(plans, args.target, args.cwd,
                                  planrules.default_timeout(args.target)
                                  if args.timeout is None else args.timeout, data,
                                  args.plans_dir))

    # Like `gate`, every refusal is exit 2 with nothing written: the caller is a
    # script piping JSON, and 1 is left to mean the tool itself broke.
    if args.command == "record":
        import planrecord
        if not os.path.isdir(args.plans_dir):
            refuse("no plans directory: {}".format(args.plans_dir))
        data = b"" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.buffer.read()
        try:
            print(planrecord.record(load(args.plans_dir)[0], data, args.done, args.trial,
                                    args.no_hold, note=args.note, live=args.live))
        except planrecord.Refused as error:
            refuse(str(error))
        return 0

    if not os.path.isdir(args.plans_dir):
        sys.exit("no plans directory: {}".format(args.plans_dir))

    # `status <status> <id>...`: argparse hands the first positional to `target`
    # and the rest to `extra`. Every refusal is exit 2 with nothing written.
    if args.command == "status":
        if not args.target:
            refuse("usage: plans status <status> <id>...")
        problems = set_statuses(load(args.plans_dir)[0], args.target, extra)
        if problems:
            refuse("\n".join(problems))
        return 0

    # `rollup`: the status roll-up over the whole tree, one "id: old -> new" line
    # per change (nothing when the tree already agrees). Idempotent.
    if args.command == "rollup":
        plans = load(args.plans_dir)[0]
        changes = rollup_changes(plans)
        for plan_id, old, new in changes:
            print("{}: {} -> {}".format(plan_id, old, new))
        if not args.dry_run:
            write_rollup(plans, changes)
        return 0

    if args.command == "tui":
        import plantui
        return plantui.run(args.plans_dir, args.project)

    plans, progress, unmarked = load(args.plans_dir)

    if args.command == "path":
        if not args.target:
            sys.exit("usage: plans path <plan-id>")
        plan = plans.get(args.target)
        if plan is None:
            sys.exit("no such plan: {}".format(args.target))
        print(plan["path"])
        return

    if args.command == "roles":
        import planroles
        return planroles.show(plans, args.project, args.json, args.round)

    if args.command == "route":
        import planrules
        return planrules.route(plans, args.plans_dir)

    if args.command == "check":
        problems = check(plans, progress, unmarked, [])
        print("\n".join(problems) if problems else "plan tree is consistent")
        # Exit 1 on drift so a script or gate can ask "is the tree consistent". The
        # default tree command prints the same drift and still exits 0.
        return 1 if problems else 0

    # Drift is always evaluated against the unfiltered set: a progress report whose
    # plan was merely filtered out is not an orphan.
    problems = check(plans, progress, unmarked, [])
    if args.project:
        plans = {n: p for n, p in plans.items() if p.get("project") == args.project}
    if args.live:
        # `redo` is unfinished work like `live` is -- a plan that was thought done and
        # was not. `trial` is the same case before it is known which way it goes: the
        # agent believes it is done, a person has not tried it yet. Leaving either out
        # would hide it from the session banner, which is the one place the status
        # most needs to show.
        plans = prune(plans, lambda p: p.get("status") in ("live", "redo", "trial"))
    if args.stale:
        plans = prune(plans, lambda p: p.get("status") == "stale")

    children = children_of(plans)
    roots = roots_of(plans)
    if not roots:
        print("no plans match")
        return
    out = []
    project = None
    for root in roots:
        # A project may hold several roots; the header names the project, not the root.
        if root.get("project") != project:
            project = root.get("project")
            out.append(paint(project or "(no project)", "1;36", color))
        render(root, children, progress, "", True, out, color, 0)
        out.append("")
    print("\n".join(out).rstrip())
    if problems:
        print(paint("\ndrift:", "31", color))
        print("\n".join(problems))


if __name__ == "__main__":
    # `doctor` and `check` answer with an exit status, which is how a script asks
    # "is this machine ready" / "is this tree consistent" without reading the report.
    sys.exit(main())
