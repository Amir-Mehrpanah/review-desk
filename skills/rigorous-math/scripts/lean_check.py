#!/usr/bin/env python3
"""Compile one Lean 4 file against the shared Mathlib project and print a JSON verdict.

Usage:
  lean_check.py FILE.lean                 check a file
  lean_check.py -                         read a statement-plus-proof snippet from stdin
  lean_check.py --snippet 'theorem t ... := by ...'
Options: --name NAME (theorem whose axioms are printed; repeatable; default: every theorem and
lemma declared in the input), --timeout SECONDS (default 600), --mem-gb GB (limit on anonymous memory, default 4),
--project DIR (default $RIGOROUS_MATH_HOME/lean or ~/.local/share/rigorous-math/lean), --keep.

A snippet without an `import` line gets `import Mathlib` prepended. The input is copied to
<project>/Checks/<unique>.lean and only that file is compiled (`lake env lean`), so no Mathlib
build is triggered. `verified` is true only when the file compiled with no error, contains no
`sorry`/`admit`, declares no `axiom`, every named theorem exists, and each depends on no axiom
beyond propext, Classical.choice and Quot.sound. Exit code 0 iff verified.
"""
import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid

STANDARD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
MAX_PARALLEL = 2  # concurrent checks per machine; further checks wait for a slot


def strip_comments(src):
    src = re.sub(r"/-.*?-/", " ", src, flags=re.S)
    return re.sub(r"--[^\n]*", " ", src)


def declared_theorems(code):
    return re.findall(r"^\s*(?:@\[[^\]]*\]\s*)?(?:private\s+|protected\s+)?(?:theorem|lemma)\s+([^\s:({\[]+)",
                      code, flags=re.M)


def tree_mem_kb(root_pid):
    """(anonymous RSS, total RSS) in kB of a process and all its descendants (Linux /proc).
    Anonymous memory is what Lean allocates; total RSS also counts the memory-mapped Mathlib
    .olean files, which are shared, file-backed and reclaimable, so only the first is limited."""
    children, mem = {}, {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
            fields = {}
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    k, _, v = line.partition(":")
                    if k in ("RssAnon", "VmRSS"):
                        fields[k] = int(v.split()[0])
            mem[int(pid)] = (fields.get("RssAnon", 0), fields.get("VmRSS", 0))
            children.setdefault(ppid, []).append(int(pid))
        except (OSError, IndexError, ValueError):
            continue
    anon = total = 0
    stack = [root_pid]
    while stack:
        p = stack.pop()
        a, t = mem.get(p, (0, 0))
        anon, total = anon + a, total + t
        stack.extend(children.get(p, []))
    return anon, total


def acquire_slot(project):
    lockdir = os.path.join(project, ".lean_check_locks")
    os.makedirs(lockdir, exist_ok=True)
    while True:
        for i in range(MAX_PARALLEL):
            fh = open(os.path.join(lockdir, f"slot{i}"), "w")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fh
            except OSError:
                fh.close()
        time.sleep(1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?")
    ap.add_argument("--snippet")
    ap.add_argument("--name", action="append", default=[])
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--mem-gb", type=float, default=4)
    root = os.environ.get("RIGOROUS_MATH_HOME", os.path.expanduser("~/.local/share/rigorous-math"))
    ap.add_argument("--project", default=os.path.join(root, "lean"))
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()

    if a.snippet is not None:
        src = a.snippet
    elif a.file == "-":
        src = sys.stdin.read()
    elif a.file:
        with open(a.file) as f:
            src = f.read()
    else:
        ap.error("give FILE, - or --snippet")
    offset = 0
    if not re.search(r"^\s*import\s", src, flags=re.M):
        src, offset = "import Mathlib\n\n" + src, 2

    code = strip_comments(src)
    names = a.name or declared_theorems(code)
    sorry = bool(re.search(r"\b(sorry|admit)\b", code))
    user_axioms = re.findall(r"^\s*axiom\s+(\S+)", code, flags=re.M)

    checks = os.path.join(a.project, "Checks")
    os.makedirs(checks, exist_ok=True)
    path = os.path.join(checks, f"C{uuid.uuid4().hex[:12]}.lean")
    tail = "".join(f"\n#print axioms {n}\n" for n in names)
    with open(path, "w") as f:
        f.write(src.rstrip() + "\n" + tail)

    env = dict(os.environ, PATH=os.path.expanduser("~/.elan/bin") + os.pathsep + os.environ.get("PATH", ""))
    slot = acquire_slot(a.project)
    t0 = time.monotonic()
    proc = subprocess.Popen(["nice", "-n", "10", "lake", "env", "lean", path], cwd=a.project, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    peak_kb, peak_total_kb, killed = 0, 0, None
    limit_kb = a.mem_gb * 1024 * 1024
    while proc.poll() is None:
        anon, total = tree_mem_kb(proc.pid)
        peak_kb, peak_total_kb = max(peak_kb, anon), max(peak_total_kb, total)
        if anon > limit_kb:
            killed = "memory"
        elif time.monotonic() - t0 > a.timeout:
            killed = "timeout"
        if killed:
            os.killpg(proc.pid, signal.SIGKILL)
            break
        time.sleep(0.2)
    out = proc.communicate()[0]
    seconds = time.monotonic() - t0
    slot.close()

    errors, warnings, infos = [], [], []
    head = re.compile(r"^\S+\.lean:(\d+):(\d+): (error|warning|info)(?:\([^)]*\))?: ?(.*)$")
    current = None
    for line in out.splitlines():
        m = head.match(line)
        if m:
            current = [f"line {int(m.group(1)) - offset}: {m.group(4)}"]
            {"error": errors, "warning": warnings, "info": infos}[m.group(3)].append(current)
        elif current is not None:
            current.append(line)
    axiom_line = re.compile(r"^'.*' (depends on axioms: \[.*\]|does not depend on any axioms)$")
    errors, warnings, infos = (["\n".join(l for l in x if not axiom_line.match(l)).strip() for x in lst]
                               for lst in (errors, warnings, infos))
    if proc.returncode not in (0, None) and not errors:
        errors.append(out.strip()[-2000:] or f"lean exited with code {proc.returncode}")
    if any("declaration uses 'sorry'" in w for w in warnings):
        sorry = True

    axioms = {}
    for n in names:
        m = re.search(rf"'{re.escape(n)}' depends on axioms: \[(.*?)\]", out, flags=re.S)
        if m:
            axioms[n] = [x.strip() for x in m.group(1).split(",") if x.strip()]
        elif re.search(rf"'{re.escape(n)}' does not depend on any axioms", out):
            axioms[n] = []
    missing = [n for n in names if n not in axioms]
    nonstandard = sorted({x for v in axioms.values() for x in v} - STANDARD_AXIOMS)
    compiled = killed is None and proc.returncode == 0 and not errors

    verdict = {
        "verified": bool(compiled and names and not sorry and not user_axioms and not missing
                         and not nonstandard),
        "compiled": compiled,
        "killed": killed,
        "contains_sorry_or_admit": sorry,
        "declared_axioms": user_axioms,
        "theorems": names,
        "theorems_not_found": missing,
        "axioms": axioms,
        "nonstandard_axioms": nonstandard,
        "errors": errors,
        "warnings": warnings,
        "infos": [i for i in infos if "depends on axioms" not in i and "does not depend on any" not in i],
        "seconds": round(seconds, 1),
        "peak_anon_mb": round(peak_kb / 1024),
        "peak_rss_incl_mapped_mathlib_mb": round(peak_total_kb / 1024),
        "lean_file": path if a.keep else None,
    }
    if not a.keep:
        os.remove(path)
    print(json.dumps(verdict, indent=2, ensure_ascii=False))
    sys.exit(0 if verdict["verified"] else 1)


if __name__ == "__main__":
    main()
