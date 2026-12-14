"""Run the unit tests in parallel processes, the modules split by their measured times.

    python3 tests/run.py quick   the inner loop: no TeX (REVIEW_DESK_TEX=none, the TeX tests skip)
    python3 tests/run.py full    the full gate: every test, TeX from REVIEW_DESK_TEX or PATH

Options: -j N processes (default 2). Each process runs its modules one after another and
reports each module's time; TIMES holds those times, so a module whose time changed much
can be updated there (a module missing from TIMES counts as 0 s and is still run).
Standard library only; run from the repository root or anywhere."""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
import traceback
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# seconds per module, measured with tests/run.py: (quick, full with TinyTeX's lualatex and latexmk)
TIMES = {
    "tests.test_agent": (17.7, 16.5),
    "tests.test_anchor": (0.0, 0.0),
    "tests.test_bib": (0.0, 0.0),
    "tests.test_build": (0.1, 43.5),
    "tests.test_citemarks": (0.0, 10.9),
    "tests.test_commentmarks": (0.0, 0.0),
    "tests.test_commit": (5.6, 6.6),
    "tests.test_compile": (7.6, 7.1),
    "tests.test_diff": (1.2, 0.8),
    "tests.test_diffmarks": (0.1, 0.9),
    "tests.test_engine": (3.2, 2.7),
    "tests.test_goaldata": (0.9, 0.8),
    "tests.test_goaltab": (1.6, 2.4),
    "tests.test_grounding": (1.4, 1.8),
    "tests.test_headings": (0.0, 0.0),
    "tests.test_hooks": (0.0, 0.0),
    "tests.test_hitl_json": (0.0, 0.0),
    "tests.test_journal": (0.0, 0.0),
    "tests.test_linemarks": (0.0, 13.7),
    "tests.test_marknumbers": (0.1, 1.2),
    "tests.test_onlypart": (0.0, 85.4),
    "tests.test_parsers": (0.0, 0.0),
    "tests.test_planmarks": (0.0, 0.1),
    "tests.test_plannode": (3.1, 4.2),
    "tests.test_plansync": (0.2, 0.2),
    "tests.test_render": (0.0, 0.0),
    "tests.test_repo": (5.2, 5.3),
    "tests.test_scancache": (0.1, 0.0),
    "tests.test_server": (3.8, 6.2),
    "tests.test_status_edit": (1.0, 1.0),
    "tests.test_store": (0.6, 1.4),
    "tests.test_synctex": (0.0, 0.0),
    "tests.test_texfork": (0.0, 80.0),
    "tests.test_panes": (3.6, 3.6),
    "tests.test_ui": (1.5, 1.5),
}


def modules():
    """Every test module: tests/test_*.py."""
    return sorted("tests." + os.path.basename(p)[:-3] for p in glob.glob(os.path.join(ROOT, "tests", "test_*.py")))


def split(names, mode, jobs):
    """`names` in `jobs` lists of about equal measured time (longest first, each to the
    least loaded list). -> [[module, ...], ...]"""
    column = 0 if mode == "quick" else 1
    cost = {n: TIMES.get(n, (0.0, 0.0))[column] for n in names}
    lists, loads = [[] for _ in range(jobs)], [0.0] * jobs
    for name in sorted(names, key=lambda n: (-cost[n], n)):
        i = loads.index(min(loads))
        lists[i].append(name)
        loads[i] += cost[name]
    return [sorted(chosen) for chosen in lists if chosen]


def child(names):
    """Run `names` in this process; the last line of stdout: JSON of the counts and each module's time."""
    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=1)
    result = runner._makeResult()
    suites, broken = [], []
    for name in names:   # all imported first, as unittest does; a module that fails to import is an error
        try:
            suites.append((name, unittest.defaultTestLoader.loadTestsFromName(name)))
        except Exception:
            traceback.print_exc()
            broken.append(name)
    times = {}
    result.startTestRun()
    for name, suite in suites:
        started = time.time()
        suite.run(result)
        times[name] = round(time.time() - started, 1)
    result.stopTestRun()
    result.printErrors()
    ok = result.wasSuccessful() and not broken
    if broken:
        print("modules that did not import: " + " ".join(broken), file=sys.stderr)
    print(json.dumps({"ran": result.testsRun, "failures": len(result.failures), "errors": len(result.errors) + len(broken),
                      "skipped": len(result.skipped), "ok": ok, "times": times}))
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("mode", choices=("quick", "full"))
    parser.add_argument("-j", "--jobs", type=int, default=2)
    parser.add_argument("--child", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return child(args.child)
    env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    if args.mode == "quick":
        env["REVIEW_DESK_TEX"] = "none"
    names = modules()
    for name in names:
        if name not in TIMES:
            print("run.py: no measured time for {} (counted as 0 s); add it to TIMES".format(name))
    started = time.time()
    procs = [(chosen, subprocess.Popen([sys.executable, os.path.abspath(__file__), args.mode, "--child"] + chosen,
                                       cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
             for chosen in split(names, args.mode, args.jobs)]
    total, ok, times = {"ran": 0, "failures": 0, "errors": 0, "skipped": 0}, True, {}
    for number, (chosen, proc) in enumerate(procs, 1):
        out = proc.communicate()[0].decode(errors="replace").rstrip("\n").split("\n")
        try:
            report = json.loads(out[-1])
        except ValueError:   # the process died before its report
            report = {"ok": False, "times": {}}
            print("\n".join(out))
        else:
            if not report["ok"]:
                print("\n".join(out[:-1]))
            for key in total:
                total[key] += report[key]
        ok = ok and report["ok"] and proc.returncode == 0
        times.update(report["times"])
        print("process {}: {:.0f} s, {}".format(number, sum(report["times"].values()), " ".join(chosen)))
    print("module times: " + ", ".join("{} {}".format(n[len("tests."):], t) for n, t in sorted(times.items(), key=lambda x: -x[1])))
    print("{} {}: ran {ran}, failures {failures}, errors {errors}, skipped {skipped}; {:.0f} s wall".format(
        args.mode, "OK" if ok else "FAILED", time.time() - started, **total))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
