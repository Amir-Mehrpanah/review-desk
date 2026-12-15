"""review-desk: the one command-line entry point.

    review-desk publish PROJECT          build with SyncTeX, write a bundle, serve it
    review-desk warm PROJECT             have its builds' warm LuaLaTeX servers ready (the desk runs it)
    review-desk serve [--port N]         run the web app on 127.0.0.1
    review-desk user add NAME            add a reviewer name (optional)
    review-desk comments list PROJECT    read the comment threads
    review-desk queue list               the comments that mention @claude, and hitl verdicts
    review-desk queue claim PROJECT THREAD [NOTE]   mark a request as being worked on
    review-desk queue answer PROJECT THREAD [--quote TEXT [--place FILE:LINE[-END]]]
                                         post an answer as "Claude" (and put the comment on TEXT)
    review-desk queue commit PROJECT THREAD [-m MESSAGE]
                                         commit only the changes on the comment's paragraphs
    review-desk angles add PROJECT UNIT "statement"
    review-desk angles choices PROJECT   what the reviewers chose
    review-desk angles status PROJECT UNIT...   choice and open comments per unit (for workflows)
    review-desk plan add-node PROJECT --file FILE --line N --parent ID
                                         a plan node and its marker for a paragraph; prints its id
    review-desk plan create-node PROJECT --id ID --file FILE --line N
                                         the plan file of the id the marker at line N names (backlog);
                                         no source file is written
    review-desk plan goal PROJECT ID     the path of a plan node's goal data (ID.goal.json)
    review-desk plan status PROJECT ID STATUS
                                         a plan node's status (the plans tool, as the page's
                                         status menu); the plan is reread
    review-desk edit PROJECT FILE --ops JSON [--base BLOB] [--thread ID]
                                         apply exact edit operations to a source file, recorded in the journal
    review-desk plan sync PROJECT [--dry-run] [--background]
                                         bring the plan tree in line with the LaTeX (plansync.py):
                                         nodes for new headings and paragraphs, moved and removed ones

Run `review-desk COMMAND --help` for the options of a command.
"""
import argparse
import json
import os
import subprocess
import sys

from . import journal as journal_mod
from . import agent, auth, bundle, config, diff, goaldata, planmarks, plansync, plantree, repo, server, source, statusedit, store, util
from . import anchor as anchor_mod


def _config(args):
    return config.Config(args.config, args.data)


def _print_json(data):
    json.dump(data, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")


def _text_arg(args):
    if getattr(args, "file", None):
        with open(args.file, encoding="utf-8") as handle:
            return handle.read()
    if args.text and args.text != "-":
        return args.text
    return sys.stdin.read()


def _unit(text):
    return text if ":" in text else "plan:" + text


def _projects(cfg, name=None):
    if name:
        return [name]
    return [m["project"] for m in bundle.list_projects(cfg.data_dir)]


def sync_soon(cfg, project_id):
    """A plan sync of the project in a process of its own, when its config turns them on (plansync.auto)."""
    try:
        entry = cfg.project(project_id)
    except config.ConfigError:
        return
    if plansync.auto(entry):
        plansync.spawn(cfg.path, cfg.data_dir, project_id)


# ---- publish / serve ---------------------------------------------------------
def cmd_publish(args):
    cfg = _config(args)
    directory, manifest = bundle.publish(cfg.project(args.project), cfg.data_dir, do_build=not args.no_build,
                                         plan_only=args.plan_only,
                                         to=args.to, remote_command=args.remote_command,
                                         level=args.level)
    print("bundle {} at {}".format(manifest["bundle_id"], directory))
    print("  pdf: {} pages, {:.1f} MB".format(manifest["pdf"]["pages"], manifest["pdf"]["bytes"] / 1e6))
    sync = manifest["synctex"]
    print("  synctex: " + ("{} spans".format(sync["spans"]) if sync["available"] else "none (page-number links only)"))
    print("  sources: {} files, commit {}{}".format(
        len(manifest["source"]["files"]), (manifest["source"]["commit"] or "none")[:12],
        " + uncommitted changes" if manifest["source"]["dirty"] else ""))
    print("  plan nodes: {}, hitl items: {}".format(manifest["plan"]["nodes"], manifest["hitl"]["items"]))
    if manifest.get("build"):
        print("  build: {} s, peak memory {} MB".format(manifest["build"]["seconds"], manifest["build"]["peak_rss_mb"]))
        if manifest["build"].get("marks_dropped"):
            print("  built without marks: the build with marks failed ({})".format(manifest["build"]["marks_dropped"]))
    if not args.plan_only and not args.to:
        sync_soon(cfg, args.project)


def cmd_warm(args):
    cfg = _config(args)
    bundle.warm(cfg.project(args.project), cfg.data_dir)


def cmd_activate(args):
    cfg = _config(args)
    with util.file_lock(bundle.build_lock_path(cfg.data_dir)):     # its prune must not race a publish
        state = bundle.activate(cfg.data_dir, args.project, args.bundle)
    print("serving bundle {}; published is {}".format(args.bundle, state["published"][:12]))


def cmd_serve(args):
    cfg = _config(args)
    os.makedirs(cfg.data_dir, exist_ok=True)
    if not args.no_agent:
        agent.start(cfg)
    server.serve(cfg.data_dir, args.port, quiet=args.quiet, secure_cookies=args.secure_cookies, config=cfg)


def cmd_projects(args):
    cfg = _config(args)
    for manifest in bundle.list_projects(cfg.data_dir):
        print("{}\t{}\tbundle {}\t{} pages".format(manifest["project"], manifest["title"],
                                                  manifest["bundle_id"], manifest["pdf"]["pages"]))


# ---- accounts ----------------------------------------------------------------
def cmd_user(args):
    cfg = _config(args)
    os.makedirs(cfg.data_dir, exist_ok=True)
    accounts = auth.Auth(cfg.data_dir)
    if args.action == "list":
        for user in accounts.users():
            print("{}\t{}\tcreated {}".format(user["id"], user["name"], user["created"]))
    elif args.action == "add":
        if not args.name:
            raise auth.AuthError("give a name")
        print("reviewer '{}' ready; anyone can also just log in with a new name".format(accounts.add_user(args.name)))
    elif args.action == "remove":
        accounts.remove_user(auth.slug(args.name or ""))
        print("removed")


# ---- comments ----------------------------------------------------------------
def _thread_text(thread, indent=""):
    lines = ["{}{} [{}] {}  ({})".format(indent, thread["id"], thread["status"],
                                        store.describe_anchor(thread["anchor"]), thread["created"])]
    quote = thread["anchor"].get("quote")
    if quote:
        lines.append("{}  > {}".format(indent, " ".join(quote.split())[:160]))
    for message in thread["messages"]:
        body = message["text"].replace("\n", "\n" + indent + "      ")
        lines.append("{}  {} ({}): {}".format(indent, message["author"], message["time"], body))
    return "\n".join(lines)


def cmd_comments(args):
    cfg = _config(args)
    if args.action == "pull":
        if not args.source:
            raise store.StoreError("give --from host:/path/to/data")
        target = args.into or os.path.join(cfg.data_dir, "pulled")
        os.makedirs(target, exist_ok=True)
        command = ["rsync", "-a", "--delete", "--exclude", "repo/", "--exclude", "repo-state.json",
                   args.source.rstrip("/") + "/review/", target.rstrip("/") + "/review/"]
        subprocess.run(command, check=True)
        print("pulled into {}; read with: review-desk --data {} comments list PROJECT".format(target, target))
        return
    st = store.Store(cfg.data_dir, args.project)
    if args.action == "show":
        thread = st.thread(args.thread)
        _print_json(thread) if args.json else print(_thread_text(thread))
        return
    threads = [t for t in st.threads() if not args.open or t["status"] == "open"]
    if args.json:
        return _print_json(threads)
    for thread in threads:
        print(_thread_text(thread))
        print()
    print("{} thread(s)".format(len(threads)))


# ---- the @claude queue ---------------------------------------------------------
def _context(cfg, project, entry):
    """What an answering agent needs: the thread, the quoted source, the plan node."""
    st = store.Store(cfg.data_dir, project)
    thread = st.thread(entry["thread"])
    out = {"project": project, "thread": thread, "asked": entry}
    directory, manifest = bundle.current_bundle(cfg.data_dir, project)
    target = thread["anchor"]
    try:   # the plan on disk now (bundle.live_plan), as the page shows it
        project_entry = cfg.project(project)
    except config.ConfigError:
        project_entry = None
    plan = bundle.live_plan(project_entry, directory, manifest, log=lambda text: None) if directory else {"nodes": {}}
    nodes = []
    if target["type"] == "source" and directory:
        try:
            src = source.Source.at(cfg.project(project)["latex_root"])
        except config.ConfigError:
            src = None
        data, _ = src.read(target["file"]) if src else (None, None)
        if data is not None:
            text = data.decode("utf-8", errors="replace")
            at = st.place(thread, text)
        if data is not None and at["status"] in ("removed", "unplaced"):
            out["source"] = {"file": target["file"], "at": at, "path_on_disk": src.path_of(target["file"]),
                             "excerpt": "(the comment is {}: {})".format(at["status"], at["reason"])}
        elif data is not None:
            lines = text.split("\n")
            lo, hi = max(1, at["line"] - 5), min(len(lines), at["end_line"] + 5)
            out["source"] = {"file": target["file"], "at": at, "path_on_disk": src.path_of(target["file"]),
                             "excerpt": "\n".join("{:>5} {}".format(n, lines[n - 1]) for n in range(lo, hi + 1))}
        nodes = [n for n in plan["nodes"].values() if (n.get("source") or {}).get("file") == target["file"]
                 and (n.get("source") or {}).get("how") != "inherited"]
    elif target["type"] == "plan":
        nodes = [plan["nodes"][target["node"]]] if target["node"] in plan["nodes"] else []
    elif target["type"] == "hitl" and directory:
        items = util.read_json(os.path.join(directory, "hitl.json"), default={"items": []})
        out["hitl"] = next((i for i in items["items"] if i["id"] == target["item"]), None)
    out["plan_nodes"] = [{k: n.get(k) for k in ("id", "title", "status", "note", "file", "body", "goal")} for n in nodes]
    return out


def _hitl_text(item):
    """A hitl item for `queue show`: kind, text, notes, places, base, options."""
    out = ["hitl item {}{}: {}".format(item["id"], " ({})".format(item["kind"]) if item.get("kind") else "", item["text"])]
    if item.get("section_title"):
        out.append("  section: " + item["section_title"])
    out += ["  note: " + note for note in item.get("notes", [])]
    for place in item.get("where", []):
        lines = place.get("lines")
        text = "  where: {}{}".format(place["file"], ":{}-{}".format(*lines) if lines else "")
        if place.get("page"):
            text += " (p {})".format(place["page"])
        if place.get("anchor"):
            text += ' anchor "{}" ({})'.format(" ".join(place["anchor"].split())[:80], place.get("anchor_status", "not looked up"))
        out.append(text)
    if not item.get("where"):
        out += ["  where: {}{}".format(r["file"], ":" + ", ".join("{}-{}".format(*l) for l in r["lines"]) if r["lines"] else "")
                for r in item.get("refs", [])]
        if item.get("pages"):
            out.append("  pages: {}-{}".format(*item["pages"]))
    if item.get("base"):
        out.append("  base: " + item["base"])
    for option in item.get("options", []):
        out.append("  option: {}{}".format(option, "  (recommended)" if option == item.get("recommended") else ""))
    return "\n".join(out)


def cmd_queue(args):
    cfg = _config(args)
    if args.action == "list":
        entries = []
        for project in _projects(cfg, args.project):
            entries += store.Store(cfg.data_dir, project).queue("done" if args.done else "pending")
        if args.json:
            return _print_json(entries)
        for entry in entries:
            print("{}  {}  {}{}{}  by {} at {}".format(entry["project"], entry["thread"],
                                                   store.describe_anchor(entry["anchor"]),
                                                   "  [{}]".format(entry["verdict"]) if entry.get("verdict") else "",
                                                   "  [working{}]".format(": " + entry["note"] if entry.get("note") else "")
                                                   if entry.get("state") == "working" else "",
                                                   entry["asked_by"], entry["time"]))
            print("    " + " ".join(entry["text"].split())[:200])
        print("{} {} request(s)".format(len(entries), "answered" if args.done else "pending"))
        return
    if not args.project or not args.thread:
        raise store.StoreError("give PROJECT and THREAD")
    st = store.Store(cfg.data_dir, args.project)
    if args.action == "show":
        pending = [e for e in st.queue() if e["thread"] == args.thread]
        entry = pending[-1] if pending else {"thread": args.thread}
        context = _context(cfg, args.project, entry)
        if args.json:
            return _print_json(context)
        print(_thread_text(context["thread"]))
        if context.get("source"):
            print("\nsource {} ({}):\n{}".format(context["source"]["file"], context["source"]["at"]["status"],
                                                context["source"]["excerpt"]))
        if entry.get("verdict"):
            print("\nverdict: {} by {}{}".format(entry["verdict"], entry.get("asked_by", "?"),
                                                ": " + entry["text"] if entry["verdict"] == "revise" else ""))
        if context.get("hitl"):
            print("\n" + _hitl_text(context["hitl"]))
        for node in context["plan_nodes"]:
            print("\nplan node {} [{}] {}\n  note: {}".format(node["id"], node["status"], node["title"], node["note"]))
        return
    if args.action == "claim":
        entries = st.claim(args.thread, args.text or "")
        print("claimed {} request(s) on {}{}".format(len(entries), args.thread,
                                                     ": " + entries[0]["note"] if entries[0]["note"] else ""))
        return
    if args.action == "answer":
        text = store._clean_text(_text_arg(args))
        if args.quote is not None:
            file_text, new = _stated_place(cfg, st, args)
            st.reanchor(args.thread, file_text, new)
        elif args.place:
            raise store.StoreError("--place needs --quote: the new text at that place")
        thread = st.reply(args.thread, store.CLAUDE, text)
        if args.quote is not None:
            print("the comment is on {}".format(store.describe_anchor(new)))
        print("posted as {} to {} ({} message(s) in the thread)".format(store.CLAUDE, thread["id"], len(thread["messages"])))
        return
    if args.action == "commit":
        path, pieces, sha, lines = _commit_at_comment(cfg, st, args)
        print("committed {} ({} change(s) on {}:{})".format(sha[:7], len(pieces), path, lines))
        sync_soon(cfg, args.project)


def _commit_at_comment(cfg, st, args):
    """queue commit: the changes on the comment's units (its paragraphs with their
    headings, markers and blank lines after them, diff.py), as its file reads
    now (the anchor relocated), and nothing else, become one commit on the
    current branch: diff.scoped, the file's hunks against HEAD (one per unit)
    that lie on those units, each whole, with the HEAD lines it replaces. A
    hunk reaching beyond them: nothing is committed and the error names its
    lines. source.Source.commit stages only that and never touches the working
    tree. It holds the lock the desk's Save and Commit hold, so commits of
    sessions that run at once are made one after the other, each with only its
    own units. -> (file, hunks, commit id, the committed lines as LINE or FIRST-LAST)"""
    target = st.thread(args.thread)["anchor"]
    if target.get("type") != "source":
        raise store.StoreError("commit: thread {} is not on source text".format(args.thread))
    src = source.Source.at(cfg.project(args.project)["latex_root"])
    if src is None:
        raise store.StoreError("commit: the project's source repository is not found")
    path = target["file"]
    with st.commit_lock():
        data, _ = src.read(path)
        if data is None:
            raise store.StoreError("commit: no file {}".format(path))
        text = data.decode("utf-8", errors="replace")
        at, _ = st.locate(st.thread(args.thread), text)
        if at["status"] == "removed":
            raise store.StoreError("commit: the comment's text was deleted; nothing was committed")
        if at["status"] == "unplaced":
            raise store.StoreError("commit: the comment is unplaced ({}); nothing was committed".format(at["reason"]))
        try:
            pieces, (first, last) = diff.scoped(src.show("HEAD", path), text, at["line"], at["end_line"])
        except diff.Straddle as error:
            raise store.StoreError("commit: in {}, {} (the comment's paragraphs); nothing was committed".format(
                path, error))
        if not pieces:
            raise store.StoreError("commit: no change against HEAD on {}:{}-{} (the comment's paragraphs); "
                                   "nothing was committed".format(path, first, last))
        lo = min(h["start"] for h in pieces)
        hi = max(h["start"] + max(h["count"], 1) - 1 for h in pieces)
        lines = str(lo) if hi <= lo else "{}-{}".format(lo, hi)
        message = args.message or "Review desk: {}:{}".format(path, lines)
        return path, pieces, src.commit(path, pieces, message), lines


def _stated_place(cfg, st, args):
    """answer --quote [--place FILE:LINE[-END]]: the anchor of the text Claude
    just wrote in answer to the thread. Without --place, the file and lines
    where the comment is now. The quote must occur verbatim exactly once there
    (anchor.place_quote); nothing else is tried. -> (file text, anchor)"""
    thread = st.thread(args.thread)
    target = thread["anchor"]
    if target.get("type") != "source":
        raise store.StoreError("--quote: thread {} is not on source text".format(args.thread))
    src = source.Source.at(cfg.project(args.project)["latex_root"])
    if src is None:
        raise store.StoreError("--quote: the project's source repository is not found")
    if args.place:
        name, _, lines = args.place.rpartition(":")
        first, _, last = lines.partition("-")
        if not name or not first.isdigit() or (last and not last.isdigit()):
            raise store.StoreError("--place must be FILE:LINE or FILE:LINE-END")
        first, last = int(first), int(last or first)
    else:
        name = target["file"]
    data, _ = src.read(name)
    if data is None:
        raise store.StoreError("--quote: no file {}".format(name))
    text = data.decode("utf-8")
    if not args.place:
        at, _ = st.locate(thread, text)
        if at["status"] in ("removed", "unplaced"):
            raise store.StoreError("--quote: the comment's text is {}; give --place FILE:LINE[-END]".format(
                "deleted" if at["status"] == "removed" else "unplaced"))
        first, last = at["line"], at["end_line"]
    try:
        new = anchor_mod.place_quote(text, name, args.quote, first, last)
    except anchor_mod.AnchorError as error:
        raise store.StoreError("--quote: {}; give the exact new text and its lines with --place FILE:LINE[-END]".format(error))
    refuse = ("--quote/--place refused: {}. The comment stays where the reviewer put it; "
              "post the answer without --quote/--place")
    if name != target["file"]:
        raise store.StoreError(refuse.format("the comment is on {}, not {}".format(target["file"], name)))
    touched, spans = st.session_rewrite(thread, text)
    if not touched:
        raise store.StoreError(refuse.format("this session did not delete or change text inside the comment's range"))
    if not any(a <= new["start"] and new["end"] <= b for a, b in spans):
        raise store.StoreError(refuse.format("the --place range is not inside text this session inserted"))
    return text, new


# ---- angles ------------------------------------------------------------------
def cmd_angles(args):
    cfg = _config(args)
    st = store.Store(cfg.data_dir, args.project)
    items = args.items or []
    if args.action == "add":
        if len(items) != 2:
            raise store.StoreError("give UNIT and the statement")
        record = st.propose_angle(_unit(items[0]), args.author, items[1], args.outline or "",
                                  round=args.round, rank=args.rank, ref=args.ref)
        print("{}: {} proposal(s); added {}".format(record["unit"], len(record["proposals"]), record["proposals"][-1]["id"]))
        return
    if args.action == "status":
        if not items:
            raise store.StoreError("give one or more UNITs")
        rows = store.unit_status(st, [_unit(u) for u in items])
        if args.json:
            return _print_json({"units": rows})
        for row in rows:
            print(row["unit"])
            print("  chosen: {} (proposed by {}, chosen by {}{})".format(
                row["statement"], row["proposed_by"], row["chosen_by"], ", edited" if row["edited"] else "")
                  if row["chosen"] else "  no angle chosen")
            for c in row["comments"]:
                print("  comment {} by {}: {}".format(c["id"], c["author"], " ".join(c["text"].split())[:200]))
        return
    if len(items) > 1:
        raise store.StoreError("give at most one UNIT")
    records = st.angles()
    if items:
        records = {k: v for k, v in records.items() if k == _unit(items[0])}
    if args.action == "choices":
        keys = ("unit", "statement", "outline", "proposed_by", "chosen_by", "time", "proposal", "edited", "ref")
        chosen = [{k: row.get(k) for k in keys} for row in store.unit_status(st, sorted(records)) if row["chosen"]]
        if args.json:
            return _print_json(chosen)
        for row in chosen:
            print("{}\n  chosen by {} at {} (proposed by {})\n  {}".format(
                row["unit"], row["chosen_by"], row["time"], row["proposed_by"], row["statement"]))
            if row["outline"]:
                print("    " + row["outline"].replace("\n", "\n    "))
        undecided = [u for u, r in sorted(records.items()) if not r.get("choice") and r["proposals"]]
        print("{} chosen, {} waiting for a choice{}".format(
            len(chosen), len(undecided), (": " + ", ".join(undecided)) if undecided else ""))
        return
    if args.json:
        return _print_json(records)
    for unit, record in sorted(records.items()):
        print(unit)
        chosen = (record.get("choice") or {}).get("proposal")
        for proposal in record["proposals"]:
            print("  {} {} {} (by {})".format("*" if proposal["id"] == chosen else "-", proposal["id"],
                                             proposal["statement"], proposal["author"]))


# ---- plan nodes ----------------------------------------------------------------
def cmd_plan(args):
    """plan add-node: what the desk's "Add node" does (planmarks.add_node), for a
    paragraph the writing loop names; plan create-node: the desk's "Create node"
    (planmarks.create_node); plan goal: the node's goal data path; plan status: the
    node's plan status (statusedit, the plans tool; the writing loop sets a paragraph
    it has written to trial), then the plan reread (publish --plan-only, after a
    running build)."""
    cfg = _config(args)
    project = cfg.project(args.project)
    plan_dir = project.get("plan_dir")
    if not plan_dir or not os.path.isdir(plan_dir):
        raise planmarks.PlanNodeError("project {} has no plan directory".format(args.project))
    if args.action == "sync":
        return _plan_sync(cfg, project, args)
    tree = plantree.load(plan_dir)
    if args.action == "status":
        if not args.id or not args.status:
            raise planmarks.PlanNodeError("status takes PROJECT, ID and STATUS")
        try:
            changed = statusedit.set_plan_status(plan_dir, args.id, args.status)
        except statusedit.StatusError as error:
            raise planmarks.PlanNodeError(error.message)
        for c in changed:
            print("{}: {} -> {}".format(c["id"], c["was"] or "none", c["status"]))
        bundle.publish(project, _config(args).data_dir, plan_only=True)   # waits for a running build to end
        return
    if args.action == "goal":
        if not args.id or args.id not in tree["nodes"]:
            raise planmarks.PlanNodeError("no plan node {}".format(args.id))
        print(goaldata.path(plan_dir, args.id))
        return
    creating = args.action == "create-node"
    if args.id or args.status or not args.file or args.line is None or not (args.node_id if creating else args.parent):
        raise planmarks.PlanNodeError("add-node takes PROJECT, --file, --line and --parent" if not creating
                                      else "create-node takes PROJECT, --id, --file and --line")
    src = source.Source.for_project(project["latex_root"], _config(args).data_dir, args.project)
    if src is None:
        raise planmarks.PlanNodeError("the project's sources are not in a git repository, so no marker can be saved")
    data, sha = src.read(args.file)
    if data is None:
        raise planmarks.PlanNodeError("no file {} under {}".format(args.file, project["latex_root"]))
    texts = {}

    def read(name):
        if name not in texts:
            got = src.read(name)[0]
            texts[name] = got.decode("utf-8", errors="replace") if got is not None else None
        return texts[name]

    names = bundle.source_files(project["latex_root"], tracked_only=True) + [args.file]
    markers = planmarks.Markers(names, read, project["main"])
    if creating:   # the desk's Create node: the marker's unknown id gets its plan file
        tree = plantree.resolve_sources(tree, read, files=names, main=project["main"], markers=markers)
        planmarks.create_node(plan_dir, tree, names, read, args.file, args.line, args.node_id, project["main"], markers)
        print(args.node_id)
        return
    node_id = planmarks.add_node(plan_dir, tree, set(markers.by_id) | set(tree["nodes"]), args.file, read(args.file),
                                 args.line, args.parent,
                                 lambda text, ops: src.save(args.file, text, sha, read(args.file), partial=False, steps=[ops]),
                                 main=args.file == project["main"])
    print(node_id)


def _plan_sync(cfg, project, args):
    """plan sync: plansync.run; --dry-run prints the changes and writes nothing,
    --background starts the sync in a process of its own and returns."""
    if args.background and not args.dry_run:
        if plansync.settings(project) is None:
            raise plansync.PlanSyncError("plan sync is off for project {}: its config has no plan_sync".format(args.project))
        plansync.spawn(cfg.path, cfg.data_dir, args.project)
        return
    result = plansync.run(project, cfg.data_dir, dry_run=args.dry_run)
    if args.quiet:
        return
    if args.json:
        return _print_json(result)
    for text in result["changes"]:
        print(text)
    for text in result["skipped"]:
        print("skipped: " + text)
    for text in result["errors"]:
        print("error: " + text)
    print("{} change(s){}{}".format(len(result["changes"]), " to make (dry run, nothing written)" if args.dry_run else " made",
                                    ", {} skipped".format(len(result["skipped"])) if result["skipped"] else ""))
    if result["errors"]:
        raise plansync.PlanSyncError("{} error(s)".format(len(result["errors"])))


# ---- parser ------------------------------------------------------------------
def cmd_edit(args):
    """edit: exact operations on one source file, recorded in the journal (kind session)."""
    cfg = _config(args)
    raw, base = args.ops, args.base
    if raw == "-":      # stdin: the ops array, or {"ops": [...], "base": blob} (wfstore.py's WFSTORE_EDIT_CMD)
        raw = sys.stdin.read()
    try:
        ops = json.loads(raw)
    except ValueError as error:
        raise store.StoreError("edit: --ops is not JSON ({})".format(error))
    if isinstance(ops, dict):
        ops, base = ops.get("ops"), base or ops.get("base")
    args.base = base
    root = cfg.project(args.project)["latex_root"]
    if os.path.isabs(args.file):
        args.file = os.path.relpath(args.file, root)
    args.thread = args.thread or os.environ.get("REVIEW_DESK_THREAD")
    src = source.Source.for_project(root, cfg.data_dir, args.project)
    if src is None:
        raise store.StoreError("edit: the project's source repository is not found")
    st = store.Store(cfg.data_dir, args.project)
    with st.commit_lock():
        data, sha = src.read(args.file)
        if data is None:
            raise store.StoreError("edit: no file {}".format(args.file))
        if args.base and args.base != sha:
            raise store.StoreError("edit: {} is blob {}, not {}; nothing was written".format(args.file, sha, args.base))
        text = data.decode("utf-8")
        try:
            after = journal_mod.apply_ops(text, ops)
        except ValueError as error:
            raise store.StoreError("edit: {}; nothing was written".format(error))
        changed = after != text
        src.journal.reconcile(args.file, src.reader(args.file))
        if changed:
            src._write(src.path_of(args.file), after.encode("utf-8"))
            src.journal.append({"file": args.file, "before": anchor_mod.text_id(text),
                                "after": anchor_mod.text_id(after), "ops": ops, "text": text,
                                "by": {"kind": "session", "thread": args.thread or ""}})
    _print_json({"ok": True, "changed": changed, "sha": anchor_mod.text_id(after)})


def build_parser():
    parser = argparse.ArgumentParser(prog="review-desk", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="project config (default: $REVIEW_DESK_CONFIG, else review-desk.local.json or review-desk.json in the current directory, then beside the code)")
    parser.add_argument("--data", help="data directory (default: data_dir of the config, or $REVIEW_DESK_DATA)")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("publish", help="build a project with SyncTeX and serve the result")
    p.add_argument("project")
    p.add_argument("--no-build", action="store_true", help="use the config's pdf and synctex instead of building")
    p.add_argument("--plan-only", action="store_true", help="reread only the plan tree and the hitl file; keep PDF and sources")
    p.add_argument("--to", metavar="HOST:DATA_DIR", help="send the bundle to another machine's data directory (rsync, ssh)")
    p.add_argument("--remote-command", help="the review-desk command on that machine (default: review-desk)")
    p.add_argument("--level", choices=bundle.LEVELS, default="normal",
                   help="normal: the full build. part: one pass up to the end of the top-level part holding the "
                   "files changed since the last full build, the parts after it left out (LuaLaTeX); the full build "
                   "when that cannot be exact. alone: a preview, one pass of that part alone, its numbers, pages and "
                   "references from the last full build (LuaLaTeX); part when it cannot be built alone")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("warm", help="have the warm LuaLaTeX servers of a project's next builds ready, no build (the desk runs it)")
    p.add_argument("project")
    p.set_defaults(func=cmd_warm)

    p = sub.add_parser("activate", help="serve a bundle already in the data directory (used by publish --to)")
    p.add_argument("project")
    p.add_argument("bundle")
    p.set_defaults(func=cmd_activate)

    p = sub.add_parser("serve", help="run the web app on 127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--quiet", action="store_true", help="no request log")
    p.add_argument("--no-agent", action="store_true", help="do not run Claude sessions for @claude requests (agent.py)")
    p.add_argument("--secure-cookies", action="store_true", help="mark the session cookie Secure (behind HTTPS)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("projects", help="list the projects being served")
    p.set_defaults(func=cmd_projects)

    p = sub.add_parser("user", help="reviewer accounts")
    p.add_argument("action", choices=["add", "list", "remove"])
    p.add_argument("name", nargs="?")
    p.set_defaults(func=cmd_user)

    p = sub.add_parser("comments", help="read comment threads; pull them from another machine")
    p.add_argument("action", choices=["list", "show", "pull"])
    p.add_argument("project", nargs="?")
    p.add_argument("thread", nargs="?")
    p.add_argument("--open", action="store_true", help="only open threads")
    p.add_argument("--json", action="store_true")
    p.add_argument("--from", dest="source", metavar="HOST:DATA_DIR", help="pull: where the app's data directory is")
    p.add_argument("--into", help="pull: local directory to mirror into (default: <data>/pulled)")
    p.set_defaults(func=cmd_comments)

    p = sub.add_parser("queue", help="comments that mention @claude, and hitl verdicts")
    p.add_argument("action", choices=["list", "show", "claim", "answer", "commit"])
    p.add_argument("project", nargs="?")
    p.add_argument("thread", nargs="?")
    p.add_argument("text", nargs="?", help="answer: the text, or - for standard input (the default); "
                                           "claim: an optional short note (what is being done)")
    p.add_argument("-f", "--file", help="answer: read the text from this file")
    p.add_argument("--quote", help="answer: the commented text as it now reads, after your edit; the comment "
                                   "is put on it (it must occur exactly once on the comment's lines, or on --place)")
    p.add_argument("--place", metavar="FILE:LINE[-END]", help="answer, with --quote: where that text now is")
    p.add_argument("-m", "--message", help="commit: the commit message (default: Review desk: FILE:LINES, the "
                                           "committed lines)")
    p.add_argument("--done", action="store_true", help="list: the answered requests")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_queue)

    p = sub.add_parser("angles", help="proposed angles and the reviewers' choices")
    p.add_argument("action", choices=["add", "list", "choices", "status"])
    p.add_argument("project")
    p.add_argument("items", nargs="*", metavar="UNIT [STATEMENT]",
                   help="a unit: a plan node id or plan:ID. "
                        "add: UNIT and the one-line statement; list, choices: an optional UNIT; status: one or more UNITs")
    p.add_argument("--outline", help="add: a short outline")
    p.add_argument("--author", default=store.CLAUDE, help="add: who proposes (default: Claude)")
    p.add_argument("--round", type=int, help="add: the workflow's angle round (1, 2, ...)")
    p.add_argument("--rank", type=int, help="add: rank within the round, 1 = serves the takeaway most directly")
    p.add_argument("--ref", help="add: the angle's id in the node's goal data (e.g. r1a)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_angles)

    p = sub.add_parser("plan", help="add a paragraph's plan node; find a node's goal data; set a node's plan status; "
                                    "sync the plan tree with the LaTeX")
    p.add_argument("action", choices=["add-node", "create-node", "goal", "status", "sync"])
    p.add_argument("project")
    p.add_argument("id", nargs="?", help="goal, status: the plan node id")
    p.add_argument("status", nargs="?", help="status: the plan status (one of {})".format(", ".join(statusedit.PLAN_STATUSES)))
    p.add_argument("--file", help="add-node, create-node: the .tex file, relative to the LaTeX root")
    p.add_argument("--line", type=int, help="add-node: the first line of the paragraph; create-node: the marker's line")
    p.add_argument("--id", dest="node_id", help="create-node: the id its marker names")
    p.add_argument("--parent", help="add-node: the plan node id the new node goes under")
    p.add_argument("--dry-run", action="store_true", help="sync: print the changes, write nothing (the default "
                                                          "settings when the project has no plan_sync config)")
    p.add_argument("--background", action="store_true", help="sync: run in a process of its own; return at once")
    p.add_argument("--quiet", action="store_true", help="sync: print nothing")
    p.add_argument("--json", action="store_true", help="sync: the result as JSON")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("edit", help="apply exact edit operations to a source file and record them in the journal")
    p.add_argument("project")
    p.add_argument("file", help="the .tex file, relative to the LaTeX root")
    p.add_argument("--ops", required=True, help="JSON: [[offset, deleted_length, inserted_text], ...], ascending, "
                                                "offsets in characters of the file as it is now; - reads it from stdin "
                                                "(also as {\"ops\": ..., \"base\": blob})")
    p.add_argument("--base", help="refuse unless the file's blob id is this one")
    p.add_argument("--thread", help="the comment thread the edit serves")
    p.set_defaults(func=cmd_edit)

    return parser


def main(argv=None):
    parser = build_parser()
    args, rest = parser.parse_known_args(argv)
    if len(rest) == 1 and not rest[0].startswith("--") and getattr(args, "text", "") is None:
        args.text = rest[0]     # `queue answer P T --quote X -`: the text after the options
    elif rest:
        parser.error("unrecognized arguments: " + " ".join(rest))
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        args.func(args)
    except (config.ConfigError, bundle.PublishError, store.StoreError, repo.RepoError, auth.AuthError,
            planmarks.PlanNodeError, plansync.PlanSyncError) as error:
        print("review-desk: {}".format(error), file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print("review-desk: `{}` failed with exit status {}".format(error.cmd[0], error.returncode), file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
