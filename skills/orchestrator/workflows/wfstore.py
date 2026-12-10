#!/usr/bin/env python3
"""The writing loops' store: goal data on the plan tree, the placement of new units, and the mechanical checks.

One tree: plan node <PLANS>/<id>.md, its goal data in <PLANS>/<id>.goal.json (docs/store.md). A paragraph is found
only by its marker line `% plan: <id>`: the paragraph is the lines after the marker up to the next blank line.

  wfstore.py summary PLANS TEXROOT [--partial ID ...] UNIT ...
      The control data of each UNIT and its descendants (in full), their ancestors, the UNITs' siblings and their
      parents' siblings (in part), and each --partial ID with its ancestors, children and siblings (in part), so that
      every position can be read off the tree. Ids, statuses, numbers and short fields only, no prose: per node its
      ordered children, plan status, marker file (and bare: true when the marker line is followed by a blank line or
      the file's end, the place of a paragraph not written yet), the control keys of its goal (CONTROL), the names of the other goal
      keys (text_keys) and context keys, its angle rounds as ids, and in full its sentence ids and roles, ledger rounds
      and entry count, and revision count. Prints one line {"sha256", "problems", "nodes"}; sha256 is over the
      canonical form (prune, canonical) of {problems, nodes}.
      With --pieces-to DIR it prints instead one short line {"sha256", "pieces": N} and writes the summary, cut into
      N pieces of whole nodes of at most --piece-chars (default 2500) canonical characters each (the problems go
      with piece 1), to DIR/summary.<first 12 hex of sha256>.json, so that an agent can copy it one piece at a time.
  wfstore.py summary-piece FILE I
      Piece I (1-based) of a summary written with --pieces-to: one line {"piece": I, "pieces": N, "sha256",
      "problems", "nodes"}; sha256 is over the canonical form of the piece's {problems, nodes}. Joined in order the
      pieces are the summary, and their {problems, nodes} have the summary's sha256.
  wfstore.py apply PLANS OPSFILE SHA256
      Applies JSON-line ops when OPSFILE has that sha256, each to <PLANS>/<node>.goal.json under its lock, written
      atomically, then removes OPSFILE. Ops: {"op":"goal","node","copy":{dst: src},"set":{key: value},"unset":[key]}
      (keys of goal; copy first);
      {"op":"set","node","key","value"} (key: context, sentences); {"op":"append","node","key","items"} (key: rounds,
      revisions, ledger.deliveries); {"op":"ledger","node","fields"} (the ledger record's fields other than entries
      and deliveries); {"op":"entry","node","entry"} (upsert a ledger entry by id); {"op":"points","node","items"}
      (upsert each {id, point, home} by id into <PLANS>/points.json, the point homes, under its lock; node is the
      unit whose decomposition set them). An op for a node without a plan file refuses the whole file.
      Prints {"ok", "error"}.
  wfstore.py add-unit PLANS --parent ID --unit document|part|section|paragraph --title T [--file F] [--label L] [--after SIB]
      Creates the plan node of a new unit: <parent>-<d|c|s|p><n>, n the first free number (the archive counts). It
      writes no text in any source file: a paragraph's goal stays in its goal data, and the paragraph enters the
      source with its first draft (insert). The node has no `place: marker` until then (`marked`), so the review
      desk does not take it for a paragraph whose marker is gone. --after puts it right after that sibling in the
      order, else it is the last child. Prints the new id; on refusal prints why and exits 1.
  wfstore.py marked PLANS ID
      Sets `place: marker` in the front matter of a plan node the writing loop made, once its marker line is in the
      source; a node that has `place: marker` already is left as it is. Prints the id; on refusal prints why and exits 1.
  wfstore.py source PLANS ID --file F --label L
      Sets the **Source:** line of a plan node the writing loop made (add-unit) once its heading is in the file, so
      the review desk places it by its label. Prints the id; on refusal prints why and exits 1.
  wfstore.py insert TEXFILE (--after-node ID | --below-marker ID | --after-label L | --end) (--line TEXT | --text TEXT | --above TEXT) ...
      Inserts the lines, with one blank line kept before and after them, after the paragraph of ID's marker, after
      the line holding \\label{L} (exactly one), or at the end (the file is created when absent); with --below-marker,
      directly below ID's marker line (exactly one), which must be bare (followed by a blank line or the file's end).
      --line is a line the engine writes (heading, label, marker); --text a line of a writer's draft, which must be
      prose only: a % comment or `% plan:` marker line, a heading (\\section, \\subsection, \\paragraph ...) or
      \\label line, or a line starting "Word count" refuses the whole insert (draft_problem); --above (with
      --below-marker only) a line put directly above the marker, unless that line is there already (a run-in
      heading). Prints {"ok", "error", "sha256" (of all the given lines, in order, joined by newlines)}.
  wfstore.py check FILE --node ID BEFORE AFTER (--bib F ... | --main TEX | --tex-root DIR) [--voice [--genre kappa|thesis|paper]]
                   [--verbatim-gate SCRIPT [--papers DIR]]
      Compares the paragraph of ID in FILE with the same paragraph in the snapshot BEFORE, copies FILE to AFTER, writes
      the changed sentences in full to AFTER.pairs.json and prints one short line: {"found", "error", "words",
      "sentences", "changed": [{"id", "first"}], "outside_changes", "missing_cites", "new_comments",
      "removed_comments", "pairs_file", "voice_flags", "verbatim", "verbatim_skipped"}. A cite key is known when a .bib of the
      document holds it: the --bib files, else those the main file TEX declares (\\bibliography{a,b} or
      \\addbibresource{x.bib}, relative to its folder), the main file being, with --tex-root, the one .tex directly in
      DIR that has \\documentclass; a main file not found or a declared .bib missing is found false. With --voice, the paragraph is measured by
      the voice norms' unit_check.py (--unit paragraph, and --genre for a kappa or thesis, whose sizes are the
      author's reviewed kappa sections; a paper passes none); each FLAG item is one string "metric = value: flag", in
      voice_flags. A failed measurement is found false with the error. With --verbatim-gate, the paragraph's prose is
      run through the project's verbatim gate (SCRIPT MAIN.tex [PAPERS_DIR], the matcher of its stop gate, given a
      main file that inputs only this paragraph; --papers is its PAPERS_DIR, else the gate's own default); each run of
      words the paragraph shares with a paper is one string in verbatim; a gate that cannot run is found false with
      the error. Without it verbatim_skipped says the check did not run.
  wfstore.py lock PLANS TEXROOT --nonce N --unit U FILE ...
      Takes the write lock of each FILE (relative to TEXROOT) for the run N: <PLANS>/.locks/<hash of the file's real
      path>.lock, created with O_EXCL, holding {file, nonce, unit, time}. A lock already held by N is kept (a run
      re-entering). When any FILE is locked by another nonce, the locks this call took are released and it prints
      {"ok": false, "error"} naming the file, the holder's nonce, unit and lock time, and the unlock command that
      clears a stale lock; else {"ok": true, "error": ""}. Exit 0 or 1.
  wfstore.py unlock PLANS TEXROOT [--nonce N] FILE ...
      Removes the lock of each FILE; with --nonce only a lock N holds. A missing lock is no error. Prints {"ok",
      "error", "removed": [files]}.
Files are UTF-8 without \\u escapes: an agent's tool call turns an escape like \\u2026 back into the character.
"""
import difflib
import fcntl
import hashlib
import json
import os
import re
import shutil
import shlex
import subprocess
import sys
import time
from pathlib import Path

CRITIQUE_DATA = Path.home() / ".claude/skills/academic-critique/critic/voice/data"
UNIT_CHECK = CRITIQUE_DATA / "unit_check.py"
MARK = re.compile(r"^%\s*plan:\s*(\S+)\s*$")
SET_KEYS = ("context", "sentences")
APPEND_KEYS = ("rounds", "revisions", "ledger.deliveries")
PREFIX = {"document": "d", "part": "c", "section": "s", "paragraph": "p"}


def dumps(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def out(v):
    print(dumps(v))


# ---------------------------------------------------------------- plan tree

def front_matter(text):
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end < 0:
        return {}
    fields = {}
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            fields[m.group(1)] = v
    return fields


def plan_nodes(plans):
    """{id: {id, parent, order, title, status, project}}; the parent is only the one the front matter names."""
    nodes = {}
    for f in sorted(plans.glob("*.md")):
        if f.name.startswith("."):
            continue
        fm = front_matter(f.read_text(encoding="utf-8", errors="replace"))
        nid = fm.get("plan") or f.stem
        nodes[nid] = {"id": nid, "parent": fm.get("parent") or None, "order": fm.get("order") or "",
                      "title": fm.get("title") or nid, "status": fm.get("status") or "", "project": fm.get("project") or ""}
    for n in nodes.values():
        if n["parent"] not in nodes:
            n["parent"] = None
    return nodes


def order_key(n):
    try:
        return (float(n["order"]), n["id"])
    except ValueError:
        return (float("inf"), n["id"])


def marker_of(line):
    m = MARK.match(line.strip())
    return m.group(1) if m else None


def markers(texroot):
    """{id: [(file relative to texroot, 1-based line)]} of every `% plan:` line under texroot."""
    found = {}
    for f in sorted(texroot.rglob("*.tex")):
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            nid = marker_of(line)
            if nid:
                found.setdefault(nid, []).append((str(f.relative_to(texroot)), i))
    return found


def is_bare(texroot, place):
    """Whether the marker at place (file relative to texroot, 1-based line) is followed by a blank line or the file's end."""
    lines = (texroot / place[0]).read_text(encoding="utf-8", errors="replace").splitlines()
    return place[1] >= len(lines) or not lines[place[1]].strip()


def goal_path(plans, nid):
    return plans / (nid + ".goal.json")


def read_goal(plans, nid):
    p = goal_path(plans, nid)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


# the goal keys the engine's control flow reads (docs/store.md); every other goal key stays in the file, named in
# text_keys, and the working agents read it there
CONTROL = ("unit", "status", "role", "shape", "part_role", "genre", "math", "heading", "heading_placed", "label", "file",
           "after", "goal_source", "angle", "handled_comments", "variant_request")


def prune(v):
    """The summary's canonical form: no null, false, 0, empty string, list or object anywhere (the engine reads an
    absent field as one of these), so a copy that drops an empty field still has the same sha256."""
    if isinstance(v, dict):
        v = {k: prune(x) for k, x in v.items()}
        return {k: x for k, x in v.items() if x not in (None, False, 0, "", [], {}) or x is True}
    if isinstance(v, list):
        return [prune(x) for x in v]
    return v


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def control_goal(goal):
    g = {k: goal[k] for k in CONTROL if k in goal}
    if isinstance(g.get("angle"), dict):            # the chosen angle's id; a user's own angle text stays in the file
        g["angle"] = {"chosen": g["angle"].get("chosen")}
    if isinstance(g.get("variant_request"), dict):  # the angle to vary and whether the set was rejected; the request stays
        g["variant_request"] = {k: g["variant_request"].get(k) for k in ("base_id", "rejected")}
    return g


def summary_node(nid, how, node, kids, place, data, bare=False):
    data = data or {}
    goal = dict(data.get("goal") or {})
    if place:
        goal.pop("file", None)                       # a paragraph's file is its marker's, never stored
    ctx = data.get("context")
    rec = {"id": nid, "children": kids, "plan_status": node["status"], "partial": how == "partial",
           "marker": place[0] if place else None, "bare": bool(place and bare), "goal": control_goal(goal),
           "text_keys": sorted(k for k in goal if k not in CONTROL),
           "context": {"genre": ctx.get("genre"), "keys": sorted(k for k in ctx if k != "genre")} if isinstance(ctx, dict) else None,
           "rounds": [{"round": r.get("round"), "angles": [{"id": a.get("id"), "desk_id": a.get("desk_id")} for a in r.get("angles") or []]}
                      for r in data.get("rounds") or []]}
    if how == "full":
        led = data.get("ledger")
        rec["sentences"] = [{"id": s.get("id"), "role": s.get("role")} for s in data.get("sentences") or []]
        rec["ledger"] = {"rounds": led.get("rounds"), "entries": len(led.get("entries") or [])} if led else None
        rec["revisions"] = len(data.get("revisions") or [])
    return rec


def summary_pieces(body, limit):
    """{problems, nodes} cut into pieces of whole nodes, each at most `limit` canonical characters (a single larger
    node is a piece of its own); the problems go with the first piece."""
    pieces, cur, size = [], {"problems": body["problems"], "nodes": []}, len(canonical(body["problems"]))
    for n in body["nodes"]:
        k = len(canonical(n)) + 1
        if cur["nodes"] and size + k > limit:
            pieces.append(cur)
            cur, size = {"problems": [], "nodes": []}, 0
        cur["nodes"].append(n)
        size += k
    pieces.append(cur)
    return [dict(p, sha256=sha(canonical(prune(p)).encode("utf-8"))) for p in pieces]


def write_pieces(folder, whole, pieces):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("summary.%s.json" % whole[:12])
    tmp = folder / (".%s.%d.new" % (path.name, os.getpid()))
    tmp.write_text(dumps({"sha256": whole, "pieces": pieces}) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    for old in folder.glob("summary.*.json"):   # earlier loads' copies, once no run can still be reading them
        try:
            if old != path and time.time() - old.stat().st_mtime > 3600:
                old.unlink()
        except OSError:
            pass


def cmd_summary_piece(path, i):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    p = data["pieces"][i - 1] if 1 <= i <= len(data["pieces"]) else None
    if p is None:
        print("no piece %d of %d in %s" % (i, len(data["pieces"]), path), file=sys.stderr)
        return 1
    out({"piece": i, "pieces": len(data["pieces"]), "sha256": p["sha256"], "problems": p["problems"], "nodes": p["nodes"]})
    return 0


def cmd_summary(plans, texroot, units, partial, pieces_to=None, piece_chars=2500):
    nodes, marks, problems = plan_nodes(plans), markers(texroot), []
    children = {}
    for n in sorted(nodes.values(), key=order_key):
        if n["parent"]:
            children.setdefault(n["parent"], []).append(n["id"])

    def kids(nid):
        ids = children.get(nid, [])
        places = [marks[c][0] if c in marks else None for c in ids]
        if ids and all(places) and len({p[0] for p in places}) == 1:   # all placed in one file: text order
            return [c for _, c in sorted(zip([p[1] for p in places], ids))]
        return ids   # else the front matter's order

    for u in units + partial:
        if u not in nodes:
            problems.append("no plan node " + u)
    scope = {}
    for u in units:
        todo = [u] if u in nodes else []
        while todo:
            n = todo.pop()
            scope[n] = "full"
            todo += kids(n)
    for u in units + partial:
        if u not in nodes:
            continue
        up = [u] if u in partial else []
        p = nodes[u]["parent"]
        while p:
            up.append(p)
            p = nodes[p]["parent"]
        # what a position needs (the engine derives position and parent_position from the tree): a unit's siblings
        # and its parent's siblings; a new unit's parent (--partial) its children and its own siblings
        parent = nodes[u]["parent"]
        if u in units and parent:
            up += kids(parent)
            if nodes[parent]["parent"]:
                up += kids(nodes[parent]["parent"])
        if u in partial:
            up += kids(u)
            if parent:
                up += kids(parent)
        for a in up:
            scope.setdefault(a, "partial")
    for nid in scope:   # a loaded node's marker must be in one place
        if len(marks.get(nid, [])) > 1:
            problems.append("the marker of %s is in %d places: %s" % (nid, len(marks[nid]), ", ".join("%s:%d" % p for p in marks[nid])))
    out_nodes = []
    for nid, how in scope.items():
        data = read_goal(plans, nid)
        if data is not None and how == "full":   # format v1: the ledger is the unit's ledger record or null
            bad = [k for k in ("revisions", "rounds", "sentences") if not isinstance(data.get(k) or [], list)]
            led = data.get("ledger") or {}
            if not isinstance(led, dict) or not isinstance(led.get("entries", []), list):
                bad.append("ledger")
            elif [e.get("id") for e in led.get("entries", [])] != ["L%d" % (i + 1) for i in range(len(led.get("entries", [])))]:
                bad.append("ledger entry ids are not L1..Ln in order")
            if bad:
                problems.append("%s.goal.json does not follow format v1: %s" % (nid, ", ".join(bad)))
                continue
        place = marks.get(nid)
        one = place[0] if place and len(place) == 1 else None
        out_nodes.append(summary_node(nid, how, nodes[nid], kids(nid), one, data, bool(one) and is_bare(texroot, one)))
    body = prune({"problems": problems, "nodes": out_nodes})
    body.setdefault("problems", [])
    body.setdefault("nodes", [])
    whole = sha(canonical(prune(body)).encode("utf-8"))
    if pieces_to:
        pieces = summary_pieces(body, piece_chars)
        write_pieces(Path(pieces_to), whole, pieces)
        out({"sha256": whole, "pieces": len(pieces)})
        return
    print(dumps({"sha256": whole, "problems": body["problems"], "nodes": body["nodes"]}))


# ---------------------------------------------------------------- apply

def write_atomic(path, text):
    tmp = path.with_name("." + path.name + ".new")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def goal_text(g):
    # one top-level key per line, so a diff of the file shows which part changed
    return "{" + ",\n".join(dumps(k) + ":" + dumps(v) for k, v in g.items()) + "}\n"


def valid_op(op):
    kind = op.get("op")
    if kind == "set":
        return op.get("key") in SET_KEYS
    if kind == "append":
        return op.get("key") in APPEND_KEYS and isinstance(op.get("items"), list)
    if kind == "goal":
        return all(isinstance(op.get(k, {}), dict) for k in ("set", "copy")) and isinstance(op.get("unset", []), list)
    if kind == "points":
        items = op.get("items")
        return isinstance(items, list) and all(isinstance(i, dict) and isinstance(i.get("id"), str)
                                               and isinstance(i.get("home"), str) for i in items)
    return kind in ("entry", "ledger")


# the point homes of the plan tree (docs/store.md): {"version": 1, "points": [{"id", "point", "home"}]}; an item
# whose id is new is appended (it must carry its point), one whose id is known gets the given home (and point)
def apply_points(plans, items):
    with open(plans / ".points.json.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = plans / "points.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"version": 1, "points": []}
        pts = data.setdefault("points", [])
        for it in items:
            at = next((p for p in pts if p.get("id") == it["id"]), None)
            if at is None:
                pts.append({"id": it["id"], "point": it.get("point", ""), "home": it["home"]})
            else:
                at.update({k: it[k] for k in ("point", "home") if it.get(k)})
        write_atomic(path, "{" + dumps("version") + ":" + dumps(data.get("version", 1)) + ",\n" + dumps("points") + ":[\n" +
                     ",\n".join(dumps(p) for p in pts) + "]}\n")


def cmd_apply(plans, opsfile, want):
    raw = opsfile.read_bytes()
    if sha(raw) != want:
        out({"ok": False, "error": "ops file sha256 mismatch"})
        return 1
    by = {}
    for line in raw.decode("utf-8").splitlines():
        if line.strip():
            op = json.loads(line)
            if not valid_op(op):
                out({"ok": False, "error": "unknown op " + line[:80]})
                return 1
            by.setdefault(op["node"], []).append(op)
    missing = [n for n in by if not (plans / (n + ".md")).is_file()]
    if missing:
        out({"ok": False, "error": "no plan node for " + ", ".join(missing)})
        return 1
    done = [n for n, ops in by.items() if any(o["op"] != "points" for o in ops) and plan_nodes(plans)[n]["status"] == "done"]
    if done:
        out({"ok": False, "error": "refused: " + ", ".join(done) + " done, its goal data is not changed"})
        return 1
    for nid, ops in by.items():
        with open(plans / ("." + nid + ".goal.json.lock"), "w") as lock:   # the review desk's lock
            fcntl.flock(lock, fcntl.LOCK_EX)
            g = read_goal(plans, nid) or {"version": 1, "node": nid, "context": None, "goal": {}, "rounds": [],
                                          "sentences": [], "ledger": None, "revisions": [], "migrated_from": None}
            for op in ops:
                if op["op"] == "points":
                    apply_points(plans, op["items"])
                    continue
                if op["op"] == "set":
                    g[op["key"]] = op["value"]
                    continue
                if op["op"] == "goal":
                    goal = g["goal"] = g.get("goal") or {}
                    for dst, src in op.get("copy", {}).items():   # before the new values: the old one kept
                        if src in goal:
                            goal[dst] = goal[src]
                    goal.update(op.get("set", {}))
                    for k in op.get("unset", []):
                        goal.pop(k, None)
                    continue
                if op["op"] == "append" and op["key"] != "ledger.deliveries":
                    g[op["key"]] = (g.get(op["key"]) or []) + op["items"]
                    continue
                rec = g["ledger"] = g.get("ledger") or {"entries": []}
                if op["op"] == "append":
                    rec["deliveries"] = (rec.get("deliveries") or []) + op["items"]
                    continue
                if op["op"] == "ledger":
                    rec.update({k: v for k, v in op["fields"].items() if k not in ("entries", "deliveries")})
                    continue
                led = rec.setdefault("entries", [])
                at = next((i for i, e in enumerate(led) if e.get("id") == op["entry"].get("id")), None)
                if at is None:
                    led.append(op["entry"])
                else:
                    led[at] = op["entry"]
            write_atomic(goal_path(plans, nid), goal_text(g))
    opsfile.unlink()
    out({"ok": True, "error": ""})
    return 0


# ---------------------------------------------------------------- new units

def refuse_done(plans, nid, what):
    """A node the user marked done holds reviewed text: no store command changes it or adds under it."""
    if plan_nodes(plans).get(nid, {}).get("status") == "done":
        print("refused: %s is done, %s" % (nid, what))
        return True
    return False

def cmd_add_unit(plans, a):
    nodes = plan_nodes(plans)
    parent, unit = a["parent"], a["unit"]
    if parent not in nodes or unit not in PREFIX:
        print("no plan node %s" % parent if parent not in nodes else "unit must be document, part, section or paragraph")
        return 1
    if refuse_done(plans, parent, "no unit is added under it"):
        return 1
    n = 1
    while any((d / ("%s-%s%d.md" % (parent, PREFIX[unit], n))).exists() for d in (plans, plans / ".archive")):
        n += 1
    nid = "%s-%s%d" % (parent, PREFIX[unit], n)
    sibs = sorted((c for c in nodes.values() if c["parent"] == parent), key=order_key)
    finite = [order_key(c)[0] for c in sibs if order_key(c)[0] != float("inf")]
    order = int(max(finite or [0])) + 1
    after = a.get("after")
    if after:   # right after that sibling, else last; orders stay whole numbers, so later siblings move up by one
        at = [c["id"] for c in sibs].index(after) if after in [c["id"] for c in sibs] else -1
        if at >= 0 and order_key(sibs[at])[0] != float("inf"):
            order = int(order_key(sibs[at])[0]) + 1
            for c in sibs[at + 1:]:
                if order_key(c)[0] != float("inf") and order_key(c)[0] >= order:
                    p = plans / ("%s.md" % c["id"])
                    t = p.read_text(encoding="utf-8")
                    p.write_text(re.sub(r"(?m)^order:.*$", "order: %d" % (int(order_key(c)[0]) + 1), t, count=1), encoding="utf-8")
    order = "%d" % order
    title = " ".join(a["title"].split())
    src = ""
    if a["file"]:
        src = "\n**Source:** `%s`%s.\n" % (a["file"], ", label `%s`" % a["label"] if a["label"] else "")
    text = ("---\nplan: %s\nproject: %s\nparent: %s\nstatus: trial\norder: %s\ntitle: %s\n---\n\n# %s\n%s\n"
            "A %s of `%s`, created by the writing loop; its goal data is in `%s.goal.json`.\n") % (
        nid, nodes[parent]["project"], parent, order, title, title, src, unit, parent, nid)
    with open(plans / ("%s.md" % nid), "x", encoding="utf-8") as f:
        f.write(text)
    print(nid)
    return 0


def cmd_source(plans, nid, a):
    if refuse_done(plans, nid, "its source is not changed"):
        return 1
    path = plans / (nid + ".md")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if not text.startswith("---\n"):   # a done node was refused above; any other plan node may be placed
        print("no plan node %s" % nid)
        return 1
    line = "**Source:** `%s`, label `%s`." % (a["file"], a["label"])
    lines = text.split("\n")
    at = next((i for i, l in enumerate(lines) if l.startswith("**Source:**")), None)
    if at is None:
        at = next(i for i, l in enumerate(lines) if l.startswith("# ")) + 1
        lines[at:at] = ["", line]
    else:
        lines[at] = line
    write_atomic(path, "\n".join(lines))
    print(nid)
    return 0


def cmd_marked(plans, nid):
    if refuse_done(plans, nid, "its place is not changed"):
        return 1
    path = plans / (nid + ".md")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    end = text.find("\n---", 4) if text.startswith("---\n") else -1
    if end >= 0 and re.search(r"^place: marker$", text[4:end], re.M):   # placed by its marker already (a bare marker's node)
        print(nid)
        return 0
    if end < 0:   # a done node was refused above; any other plan node may be placed
        print("no plan node %s" % nid)
        return 1
    if not re.search(r"^place:", text[4:end], re.M):
        text = text[:end] + "\nplace: marker" + text[end:]
        write_atomic(path, text)
    print(nid)
    return 0


def paragraph_end(lines, at):
    """Index after the paragraph whose marker is at index `at`: the lines below it up to a blank or marker line."""
    end = at + 1
    while end < len(lines) and lines[end].strip() and not marker_of(lines[end]):
        end += 1
    return end


DRAFT_BAD = ((re.compile(r"^\s*%\s*plan:"), "a `% plan:` marker line"), (re.compile(r"^\s*%"), "a % comment line"),
             (re.compile(r"^\s*\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\s*[{\[]"), "a heading line"),
             (re.compile(r"^\s*\\label\{"), "a \\label line"), (re.compile(r"^\s*word count", re.I), 'a "Word count" line'))


def draft_problem(lines):
    """Why the lines of a writer's draft are not prose only, or None; the engine's draftProblem is the same rule."""
    for l in lines:
        for pat, what in DRAFT_BAD:
            if pat.search(l):
                return "the draft is not prose only: it has %s (`%s`)" % (what, l.strip()[:60])
    return None


def cmd_insert(file, where, items):
    lines = file.read_text(encoding="utf-8").splitlines() if file.is_file() else []
    fail = lambda e: out({"ok": False, "error": e, "sha256": ""}) or 1
    bad = draft_problem([t for k, t in items if k == "text"])
    if bad:
        return fail(bad)
    above = [t for k, t in items if k == "above"]
    if above and where[0] != "marker":
        return fail("--above goes with --below-marker only")
    given = "\n".join(t for _, t in items)
    items = [(k, t) for k, t in items if k != "above"]
    if where[0] in ("node", "marker"):
        hits = [i for i, l in enumerate(lines) if marker_of(l) == where[1]]
        if len(hits) != 1:
            return fail("the marker of %s is in %d places in %s" % (where[1], len(hits), file))
        if where[0] == "marker" and hits[0] + 1 < len(lines) and lines[hits[0] + 1].strip():
            return fail("the marker of %s in %s is not bare: line %d below it is not blank" % (where[1], file, hits[0] + 2))
        at = paragraph_end(lines, hits[0]) if where[0] == "node" else hits[0] + 1
    elif where[0] == "label":
        hits = [i for i, l in enumerate(lines) if "\\label{%s}" % where[1] in l]
        if len(hits) != 1:
            return fail("\\label{%s} is in %d places in %s" % (where[1], len(hits), file))
        at = hits[0] + 1
    else:
        at = len(lines)
    for _, t in items:   # a label the lines bring must be new to the file
        for lab in re.findall(r"\\label\{([^}]*)\}", t):
            if any("\\label{%s}" % lab in l for l in lines):
                return fail("\\label{%s} already exists in %s" % (lab, file))
    block = [t for _, t in items]
    pre = [""] if where[0] != "marker" and at > 0 and lines[at - 1].strip() and block and block[0].strip() else []
    post = [""] if at < len(lines) and lines[at].strip() and block and block[-1].strip() else []
    # a run-in heading above a bare marker (at - 1 is the marker's line), kept once
    mk = at - 1
    head = [t for t in above if not (mk > 0 and lines[mk - 1].strip() == t.strip())]
    lines = lines[:mk] + head + lines[mk:] if head else lines
    at += len(head)
    file.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(file, "\n".join(lines[:at] + pre + block + post + lines[at:]) + "\n")
    out({"ok": True, "error": "", "sha256": sha(given.encode("utf-8"))})
    return 0


# ---------------------------------------------------------------- check

ABBR = ("e.g.", "i.e.", "et al.", "vs.", "Fig.", "Sec.", "Eq.", "cf.", "etc.")


def split_sentences(par):
    p = " ".join(par.split())
    for i, a in enumerate(ABBR):
        p = p.replace(a, "ABBR%dZ" % i)
    res = []
    for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\\$(])", p):
        for i, a in enumerate(ABBR):
            s = s.replace("ABBR%dZ" % i, a)
        if s.strip():
            res.append(s.strip())
    return res


def locate(lines, nid):
    """(start, end) of the paragraph below the marker of nid, or None when the marker is missing or doubled."""
    hits = [i for i, l in enumerate(lines) if marker_of(l) == nid]
    if len(hits) != 1:
        return None
    return (hits[0] + 1, paragraph_end(lines, hits[0]))


def prose(lines):
    return "\n".join(l for l in lines if not l.lstrip().startswith("%"))


def word_count(text):
    try:
        sys.path.insert(0, str(CRITIQUE_DATA))
        from unit_check import clean, words  # noqa: E402
        paragraphs = [p for p in clean(text).split("\n\n") if p.strip()]
        return sum(len(words(" ".join(p.split()))) for p in paragraphs)
    except Exception:
        return len(re.findall(r"[A-Za-z][A-Za-z0-9'\-]*", re.sub(r"\\cite\w*\{[^}]*\}", "", text)))


def cite_keys(text):
    res = []
    for m in re.finditer(r"\\cite\w*\*?(?:\[[^\]]*\])*\{([^}]*)\}", text):
        res += [k.strip() for k in m.group(1).split(",") if k.strip()]
    return res


def main_tex(root):
    """The document's main file: the one .tex directly in root that has \\documentclass."""
    hits = [f for f in sorted(Path(root).glob("*.tex")) if re.search(r"^\s*\\documentclass", f.read_text(encoding="utf-8", errors="replace"), re.M)]
    if len(hits) != 1:
        raise ValueError("%d .tex files with \\documentclass directly in %s; pass args.main or args.bib" % (len(hits), root))
    return hits[0]


def declared_bibs(main):
    """The .bib files the main file declares: \\bibliography{a,b} and \\addbibresource{x.bib}, relative to its folder."""
    text = re.sub(r"(?<!\\)%.*", "", Path(main).read_text(encoding="utf-8", errors="replace"))
    names = [n.strip() for m in re.finditer(r"\\bibliography\{([^}]*)\}", text) for n in m.group(1).split(",") if n.strip()]
    names += [m.group(1).strip() for m in re.finditer(r"\\addbibresource(?:\[[^\]]*\])?\{([^}]*)\}", text)]
    files = [Path(main).parent / (n if n.endswith(".bib") else n + ".bib") for n in names]
    if not files:
        raise ValueError("%s declares no bibliography" % main)
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise ValueError("%s declares a bibliography that is not there: %s" % (main, ", ".join(missing)))
    return files


def bib_keys(files):
    keys = set()
    for f in files:
        try:
            keys |= set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", f.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            pass
    return keys


def voice_flags(text, genre=None):
    """The FLAG items unit_check.py gives the paragraph, as "metric = value: flag" strings; raises on a failed run.
    A kappa or thesis is measured with --genre (norms.json genre_kappa); a paper, or no genre, with the default norms."""
    g = ["--genre", genre] if genre in ("kappa", "thesis") else []
    r = subprocess.run([sys.executable, "-I", str(UNIT_CHECK), "--json", "--unit", "paragraph"] + g + ["-"], input=text,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("unit_check.py failed: " + (r.stderr.strip() or r.stdout.strip())[-300:])
    if r.stdout.strip() == "no sentences found":
        return []
    return ["%s = %s: %s" % (i["metric"], i["value"], i["flag"])
            for i in json.loads(r.stdout)["items"] if str(i["flag"]).startswith("FLAG")]


def verbatim_runs(gate, papers, text):
    """The runs of >= the gate's minimum words the paragraph shares with the papers, one string each ("N words shared
    with PAPER: \"words\""). The matcher is the project's verbatim gate script (GATE [MAIN.tex [PAPERS_DIR]], exit 0
    clean, 2 with hit lines "chapters/F:L: ..."), run on a main file in a temporary folder that inputs only this
    paragraph; PAPERS empty leaves the gate its own default. Raises RuntimeError when the gate cannot run."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="wf-verbatim-") as tmp:
        (Path(tmp) / "chapters").mkdir()
        (Path(tmp) / "chapters" / "paragraph.tex").write_text(text + "\n", encoding="utf-8")
        (Path(tmp) / "main.tex").write_text("\\input{chapters/paragraph}\n", encoding="utf-8")
        x = lambda q: os.path.expandvars(os.path.expanduser(q))
        cmd = [x(gate), str(Path(tmp) / "main.tex")] + ([x(papers)] if papers else [])
        try:
            r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError("the verbatim gate %s did not run: %s" % (gate, e))
    hits = [re.sub(r"^chapters/paragraph\.tex:[0-9-]+:\s*", "", l) for l in r.stdout.splitlines() if l.startswith("chapters/paragraph.tex:")]
    if r.returncode == 0 or (r.returncode == 2 and hits):
        return hits
    raise RuntimeError("the verbatim gate %s failed (exit %d): %s" % (gate, r.returncode, (r.stderr.strip() or r.stdout.strip())[-300:]))


def cmd_check(args):
    file, before, after, nid = Path(args["file"]), Path(args["before"]), Path(args["after"]), args["node"]
    try:
        bibs = [Path(b) for b in args["bib"]] or declared_bibs(args["main"] or main_tex(args["tex_root"] or "."))
    except (OSError, ValueError) as e:
        out({"found": False, "error": "the bibliography could not be read: %s" % e, "words": 0, "sentences": 0, "changed": [],
             "outside_changes": [], "missing_cites": [], "new_comments": [], "removed_comments": [], "pairs_file": "",
             "voice_flags": [], "verbatim": [], "verbatim_skipped": ""})
        return 0
    new = file.read_text(encoding="utf-8").splitlines()
    old = before.read_text(encoding="utf-8").splitlines() if before.is_file() else []
    ro = locate(old, nid) if old else None
    rn = locate(new, nid)
    # a paragraph whose marker is not in both versions exactly once is an error, never diffed against a guess
    if (old and not ro) or not rn:
        where = "the previous snapshot " + str(before) if old and not ro else str(file)
        out({"found": False, "error": "the marker `% plan: " + nid + "` is missing or doubled in " + where,
             "words": 0, "sentences": 0, "changed": [], "outside_changes": [], "missing_cites": [],
             "new_comments": [], "removed_comments": [], "pairs_file": "", "voice_flags": [], "verbatim": [],
             "verbatim_skipped": ""})
        return 0
    old_par = old[ro[0]:ro[1]] if ro else []
    new_par = new[rn[0]:rn[1]]
    # sentences of the paragraph now that were not in it before, each paired with its most similar old sentence
    olds, news = split_sentences(prose(old_par)), split_sentences(prose(new_par))
    pairs = []
    for s in news:
        if s in olds:
            continue
        best = max(olds, key=lambda o: difflib.SequenceMatcher(None, o, s).ratio(), default="")
        pairs.append({"id": "c%d" % (len(pairs) + 1), "before": best, "after": s})
    # lines changed outside the paragraph
    rest_old = old[:ro[0]] + ["<paragraph>"] + old[ro[1]:] if ro else old
    rest_new = new[:rn[0]] + ["<paragraph>"] + new[rn[1]:]
    outside = []   # nothing to compare when there is no snapshot
    for tag, a, b, c, d in (difflib.SequenceMatcher(None, rest_old, rest_new, autojunk=False).get_opcodes() if old else []):
        if tag == "equal":
            continue
        outside += ["-" + l[:118] for l in rest_old[a:b]] + ["+" + l[:118] for l in rest_new[c:d]]
    # comment lines added or removed anywhere in the file (marker lines aside)
    com = lambda ls: [l.strip() for l in ls if l.lstrip().startswith("%") and not marker_of(l)]
    co, cn = com(old), com(new)
    added = [c for c in cn if cn.count(c) > co.count(c)]
    removed = [c for c in co if co.count(c) > cn.count(c)]
    # a key is missing when this round added it and no .bib holds it; TODO-* placeholders are the user's to fill
    keys, had = bib_keys(bibs), set(cite_keys(prose(old_par)))
    missing = sorted({k for k in cite_keys(prose(new_par)) if k not in keys and k not in had and not k.startswith("TODO")})
    # the voice norms, measured on the paragraph after the edit
    flags = []
    if args["voice"]:
        try:
            flags = voice_flags("\n".join(new_par), args["genre"])
        except (RuntimeError, ValueError, KeyError) as e:
            out({"found": False, "error": "the voice check failed: %s" % e, "words": 0, "sentences": 0, "changed": [],
                 "outside_changes": [], "missing_cites": [], "new_comments": [], "removed_comments": [], "pairs_file": "",
                 "voice_flags": [], "verbatim": [], "verbatim_skipped": ""})
            return 0
    # runs the paragraph shares word for word with the included papers, by the project's verbatim gate
    verbatim, skipped = [], ""
    if args["verbatim_gate"]:
        try:
            verbatim = verbatim_runs(args["verbatim_gate"], args["papers"], prose(new_par))
        except RuntimeError as e:
            out({"found": False, "error": str(e), "words": 0, "sentences": 0, "changed": [], "outside_changes": [],
                 "missing_cites": [], "new_comments": [], "removed_comments": [], "pairs_file": "", "voice_flags": [],
                 "verbatim": [], "verbatim_skipped": ""})
            return 0
    else:
        skipped = "no --verbatim-gate given: the paragraph was not checked for text shared with the papers"
    after.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(file, after)
    pairs_file = after.with_name(after.name + ".pairs.json")
    pairs_file.write_text(dumps(pairs), encoding="utf-8")
    out({"found": True, "error": "", "words": word_count("\n".join(new_par)), "sentences": len(news),
         "changed": [{"id": p["id"], "first": " ".join(p["after"].split()[:5])} for p in pairs],
         "outside_changes": outside[:20], "missing_cites": missing,
         "new_comments": sorted(set(added)), "removed_comments": sorted(set(removed)),
         "pairs_file": str(pairs_file), "voice_flags": flags,
         "verbatim": verbatim, "verbatim_skipped": skipped})
    return 0


# ---------------------------------------------------------------- per-file write locks of a run

def lock_path(plans, texroot, f):
    real = os.path.realpath(os.path.join(str(texroot), f))
    return plans / ".locks" / (sha(real.encode("utf-8"))[:16] + ".lock")


def read_lock(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cmd_lock(plans, texroot, a, files):
    if not a["nonce"] or not files:
        out({"ok": False, "error": "lock needs --nonce and at least one file"})
        return 1
    (plans / ".locks").mkdir(parents=True, exist_ok=True)
    taken = []
    for f in dict.fromkeys(files):
        path = lock_path(plans, texroot, f)
        rec = {"file": f, "nonce": a["nonce"], "unit": a["unit"] or "", "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            held = read_lock(path)
            if held.get("nonce") == a["nonce"]:
                continue
            for t in taken:
                t.unlink()
            unlock = "python3 -I %s unlock %s %s %s" % (shlex.quote(os.path.abspath(__file__)), shlex.quote(str(plans)),
                                                       shlex.quote(str(texroot)), shlex.quote(f))
            out({"ok": False, "error": "%s is locked by another run: nonce %s, unit %s, locked at %s (lock file %s). Units of one "
                 "file never run in parallel: wait for that run to end. If it is no longer running (it crashed), clear the stale "
                 "lock with: %s" % (f, held.get("nonce", "?"), held.get("unit", "?"), held.get("time", "?"), path, unlock)})
            return 1
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(dumps(rec) + "\n")
        taken.append(path)
    out({"ok": True, "error": ""})
    return 0


def cmd_unlock(plans, texroot, a, files):
    removed = []
    for f in dict.fromkeys(files):
        path = lock_path(plans, texroot, f)
        if not path.exists() or (a["nonce"] and read_lock(path).get("nonce") != a["nonce"]):
            continue
        path.unlink(missing_ok=True)
        removed.append(f)
    out({"ok": True, "error": "", "removed": removed})
    return 0


# ---------------------------------------------------------------- command line

def options(rest, names, multi=(), flags=()):
    """--name value options, --flag switches and positionals; a `multi` option collects a list, and `seq` keeps
    every multi option in order with its name."""
    a, pos, seq, i = dict({n: None for n in names}, **{n: [] for n in multi}, **{n: False for n in flags}), [], [], 0
    while i < len(rest):
        k = rest[i][2:].replace("-", "_") if rest[i].startswith("--") else None
        if k in flags:
            a[k] = True
            i += 1
        elif (k in multi or k in names) and i + 1 < len(rest):
            if k in multi:
                a[k].append(rest[i + 1])
                seq.append((k, rest[i + 1]))
            else:
                a[k] = rest[i + 1]
            i += 2
        else:
            pos.append(rest[i])
            i += 1
    return a, pos, seq


def main(argv):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "summary":
        a, pos, _ = options(rest, ("pieces_to", "piece_chars"), ("partial",))
        cmd_summary(Path(pos[0]), Path(pos[1]), pos[2:], a["partial"], a["pieces_to"], int(a["piece_chars"] or 2500))
        return 0
    if cmd == "summary-piece":
        return cmd_summary_piece(rest[0], int(rest[1]))
    if cmd == "apply":
        return cmd_apply(Path(rest[0]), Path(rest[1]), rest[2])
    if cmd == "add-unit":
        a, pos, _ = options(rest, ("parent", "unit", "title", "file", "label", "after"))
        return cmd_add_unit(Path(pos[0]), a)
    if cmd == "marked":
        a, pos, _ = options(rest, ())
        return cmd_marked(Path(pos[0]), pos[1])
    if cmd == "source":
        a, pos, _ = options(rest, ("file", "label"))
        return cmd_source(Path(pos[0]), pos[1], a)
    if cmd == "insert":
        a, pos, seq = options(rest, ("after_node", "below_marker", "after_label"), ("line", "text", "above"), ("end",))
        where = (("node", a["after_node"]) if a["after_node"] else ("marker", a["below_marker"]) if a["below_marker"]
                 else ("label", a["after_label"]) if a["after_label"] else ("end", None))
        return cmd_insert(Path(pos[0]), where, seq)
    if cmd in ("lock", "unlock"):
        a, pos, _ = options(rest, ("nonce", "unit"))
        return (cmd_lock if cmd == "lock" else cmd_unlock)(Path(pos[0]), Path(pos[1]), a, pos[2:])
    if cmd == "check":
        a, pos, _ = options(rest, ("node", "main", "tex_root", "genre", "verbatim_gate", "papers"), ("bib",), ("voice",))
        if a["genre"] not in (None, "kappa", "thesis", "paper"):
            print("check: --genre must be kappa, thesis or paper", file=sys.stderr)
            return 2
        a["file"], a["before"], a["after"] = pos
        return cmd_check(a)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
