"""Claude Code hooks for desk sessions: source files change only through journaled edits.

`agent.py` gives every session these hooks (--settings). Each runs as
`python3 hooks.py pre|post`, with the hook's JSON on standard input, and the desk's
context in the environment: REVIEW_DESK_DATA (data dir), REVIEW_DESK_PROJECT,
REVIEW_DESK_ROOT (the project's latex_root) and REVIEW_DESK_THREAD.

pre   denies Write on an existing file inside latex_root, and a Bash command that names a
      path inside latex_root together with a write operator; for Edit/MultiEdit it saves the
      file's text before the edit (by tool_use_id).
post  computes the exact operations of an Edit/MultiEdit on that text (old_string occurs
      once, or every occurrence with replace_all: offsets in the text before are defined),
      checks they give the file as it is now, and appends journal entries by kind "session".
      When they do not (another writer got in between), the change is journaled as the
      character diff from the last journaled text, by kind "external" (Journal.reconcile).
Only the standard library; works on the hook's JSON alone."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewdesk import anchor, journal, util   # noqa: E402

WRITE_TOOLS = ("Edit", "MultiEdit")
OPERATOR = re.compile(r"(?:^|[\s;&|(])(?:tee|mv|cp|rm|truncate|install|ln|dd|shred)(?=\s|$)"
                      r"|\b(?:sed|perl|ruby)\b[^|;&\n]*\s(?:-[A-Za-z]*i|--in-place)"
                      r"|\b(?:python3?|node)\b[^\n]*(?:\.write|write_text|write_bytes|writeFile|"
                      r"open\([^)]*['\"][wax+]|-i\b)")


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def resolve(path, cwd):
    return os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd or ".", path))


def has_write(command):
    plain = re.sub(r"\d*>&\d*|&>\s*/dev/null|\d*>>?\s*/dev/null", " ", command)
    return bool(re.search(r"(?<![<>])>", plain) or OPERATOR.search(plain))


def names_root(command, root, cwd):
    """Whether the command names a path inside root: its absolute path, a relative path to it,
    or no path at all while it runs inside root."""
    root = os.path.realpath(root)
    if root in command or root in command.replace(os.path.abspath(root), root):
        return True
    if cwd and inside(cwd, root):
        return True
    rel = os.path.relpath(root, cwd) if cwd else None
    return bool(rel and not rel.startswith("..") and rel != "." and rel in command)


def decide(data, root):
    """-> a reason to deny the PreToolUse call `data`, or None."""
    tool, args, cwd = data.get("tool_name"), data.get("tool_input") or {}, data.get("cwd")
    if tool == "Write":
        full = resolve(args.get("file_path") or "", cwd)
        if inside(full, root) and os.path.exists(full):
            return ("Write would rewrite {} without an exact record of the change; use the Edit tool "
                    "(an exact replacement) instead.".format(args.get("file_path")))
    elif tool == "Bash":
        command = args.get("command") or ""
        if names_root(command, root, cwd) and has_write(command):
            return ("This command writes a file of the project's source; source files change only "
                    "with the Edit tool, so the desk can keep every comment on its text.")
    return None


def edit_steps(tool, args, text):
    """The texts and operations of an Edit or MultiEdit on `text`: [(ops, text after)]."""
    edits = args.get("edits") if tool == "MultiEdit" else [args]
    steps = []
    for edit in edits:
        old, new = edit.get("old_string"), edit.get("new_string")
        if not old or not isinstance(new, str):
            raise ValueError("no old_string")
        count = text.count(old)
        if count == 0 or (count > 1 and not edit.get("replace_all")):
            raise ValueError("old_string occurs {} times".format(count))
        ops, at = [], 0
        while True:
            at = text.find(old, at)
            if at < 0:
                break
            ops.append([at, len(old), new])
            at += len(old)
        steps.append((ops, journal.apply_ops(text, ops)))
        text = steps[-1][1]
    return steps


def stash_path(env, tool_use_id):
    return os.path.join(env["REVIEW_DESK_DATA"], "review", util.safe_name(env["REVIEW_DESK_PROJECT"]),
                        "agent", "pre", util.safe_name(tool_use_id))


def pre(data, env):
    """-> the JSON to print (deny) or None; for an Edit, saves the file's text first."""
    root = env["REVIEW_DESK_ROOT"]
    reason = decide(data, root)
    if reason:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    tool, args = data.get("tool_name"), data.get("tool_input") or {}
    if tool in WRITE_TOOLS and data.get("tool_use_id"):
        full = resolve(args.get("file_path") or "", data.get("cwd"))
        if inside(full, root) and os.path.isfile(full):
            with open(full, "rb") as handle:
                content = handle.read()
            path = stash_path(env, data["tool_use_id"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(content)
    return None


def post(data, env):
    """Append the journal entries of an Edit/MultiEdit; -> how many."""
    tool, args = data.get("tool_name"), data.get("tool_input") or {}
    if tool not in WRITE_TOOLS or not data.get("tool_use_id"):
        return 0
    path = stash_path(env, data["tool_use_id"])
    if not os.path.isfile(path):
        return 0
    with open(path, "rb") as handle:
        before = handle.read()
    os.remove(path)
    full = resolve(args.get("file_path") or "", data.get("cwd"))
    with open(full, "rb") as handle:
        now = handle.read()
    text = before.decode("utf-8")
    log = journal.Journal(env["REVIEW_DESK_DATA"], util.safe_name(env["REVIEW_DESK_PROJECT"]))
    rel = os.path.relpath(full, os.path.realpath(env["REVIEW_DESK_ROOT"]))
    def disk():                              # the file as it is now, never the stash
        with open(full, "rb") as handle:
            return handle.read().decode("utf-8")
    try:
        steps = edit_steps(tool, args, text)
        exact = steps[-1][1].encode("utf-8") == now
    except ValueError:
        exact = False
    if exact:
        # the edit made `now` of the stash, so the stash is the text just before it: an unseen
        # write before the stash is journaled first. reconcile refuses the stash when it is an
        # earlier text of the chain (another session wrote since), never a backwards diff.
        log.reconcile(rel, text)
        last = [e["after"] for e in log.entries(rel)][-1:]
        if last and last[0] != anchor.text_id(text):
            exact = False                    # refused: the stash is stale
    if not exact:                            # another writer got in between: journaled from the disk
        log.put_blob(text)                   # the base of the diff, when the file has no entry yet
        log.reconcile(rel, disk, base=anchor.text_id(text))
        raise ValueError("the file is not what the edit makes of the text before it; journaled as a diff")
    by = {"kind": "session", "thread": env.get("REVIEW_DESK_THREAD", "")}
    for ops, after in steps:
        a, b = anchor.text_id(text), anchor.text_id(after)
        if a != b:
            log.append({"file": rel, "before": a, "after": b, "ops": ops, "by": by, "text": text})
        text = after
    return len(steps)


def settings(python=None):
    """The --settings value (JSON text) that installs these hooks."""
    base = "{} {}".format(python or sys.executable, os.path.abspath(__file__))
    def hook(event, matcher):
        return [{"matcher": matcher, "hooks": [{"type": "command", "command": base + " " + event}]}]
    return json.dumps({"hooks": {"PreToolUse": hook("pre", "Write|Edit|MultiEdit|Bash"),
                                 "PostToolUse": hook("post", "Edit|MultiEdit")}})


def main(argv=None, stdin=None, env=None):
    argv, env = argv or sys.argv[1:], env or os.environ
    try:
        data = json.load(stdin or sys.stdin)
        if argv[0] == "pre":
            out = pre(data, env)
            if out:
                print(json.dumps(out))
        else:
            post(data, env)
    except Exception as error:      # never block a session on a hook's own failure, except by a deny
        print("review-desk hook: {}".format(error), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
