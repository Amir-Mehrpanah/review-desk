#!/usr/bin/env python3
"""Re-run every mechanical check on the whole cited_papers/grounding.json (a commit gate).

usage: check.py [--root R] [--latex L] [--bib B] [--json]
Per stored record: the record schema, then the key, stale, paper identity, quote (two independent
methods, page equal to the stored page, not in the bibliography, not a heading or reference
line) and explanation checks of checks.py. Per paper: a `downloaded` or `manual` paper has its
PDF, its text file and passes the identity check; a `missing` or `mismatch` paper has a known
`reason` and a non-empty `tried` list (fetch.py); a `mismatch` paper is cited by no record other
than `unavailable`. A candidate paper (fetch.py --candidate-bib) whose key is not in the bib
is identified against its candidate bib. Prints each failure; exit 1 when there is any, 0 when all pass.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402
import common  # noqa: E402


def run(paths):
    ctx = checks.Context(paths)
    store = common.load_store(paths.store)
    failures = []
    for key, paper in store["papers"].items():
        status = paper.get("status")
        if status not in ("downloaded", "manual", "missing", "mismatch"):
            failures.append({"paper": key, "reasons": ["unknown status {}".format(status)]})
        elif status in ("missing", "mismatch"):
            reasons = checks.check_paper_trail(paper)
            if reasons:
                failures.append({"paper": key, "reasons": reasons})
        elif status in ("downloaded", "manual"):
            entry, why = checks.paper_entry(key, paper, ctx.bib)
            why = why or checks.identity(paths.pdf(key), entry)
            reasons = ["identity: " + why] if why else []
            if not os.path.exists(paths.text(key)):
                reasons.append("no text file")
            if reasons:
                failures.append({"paper": key, "reasons": reasons})
    ids = set()
    for rec in store["citations"]:
        reasons = checks.check_record_schema(rec)
        if rec.get("id") in ids:
            reasons.append("duplicate id")
        ids.add(rec.get("id"))
        if not reasons:
            page, _, more = checks.check_citation(ctx, rec)
            reasons += more
            if not more and rec["verdict"] in ("grounded", "partial") and page != rec["page"]:
                reasons.append("stored page {} but the quote is on page {}".format(rec["page"], page))
        if reasons:
            failures.append({"id": rec.get("id"), "key": rec.get("key"), "line": rec.get("line"),
                             "reasons": reasons})
    return len(store["citations"]), failures


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true")
    common.add_path_args(p)
    args = p.parse_args(argv)
    n, failures = run(common.Paths(args))
    if args.json:
        print(json.dumps({"records": n, "failures": failures}, indent=2, ensure_ascii=False))
    else:
        for f in failures:
            print("FAIL", f.get("paper") or "{} {} line {}".format(f["id"], f["key"], f["line"]),
                  "-", "; ".join(f["reasons"]))
        print("{} records, {} failures".format(n, len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
