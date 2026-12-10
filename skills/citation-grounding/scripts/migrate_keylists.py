#!/usr/bin/env python3
"""One-time: rewrite the id and claim_sha256 of records written while \\cite key lists still
counted (common.upgrade_record), so they are stored the way collect.py now computes them.

usage: migrate_keylists.py [--dry-run] [--root R] [--latex L]
Only records whose stored id and hash are the legacy ones (claim with key lists) change; their
anchor, claim and every other field stay as written. Reports each id change, ids that would
collide (two records of one file, key and sentence differing only in a key list), and anchors
that are no longer unique once key lists do not count: such an anchor (often a bare \\cite{..})
is replaced by the anchor collect.py now gives the citation of the same id, when there is one;
otherwise check.py fails it and grounding is re-run on it. load_store already upgrades in memory, so the scripts work before this is run; the
review desk reads the file and needs it run once.
"""
import argparse
import collections
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect  # noqa: E402
import common  # noqa: E402


def plan(paths):
    with open(paths.store, encoding="utf-8") as f:
        recs = json.load(f).get("citations", [])
    changed, files = [], {}
    for rec in recs:
        new = copy.deepcopy(rec)
        if common.upgrade_record(new):
            changed.append({"old": rec["id"], "new": new["id"], "file": rec["file"],
                            "line": rec["line"], "key": rec["key"]})
        rec["_new"] = new["id"]
    count = collections.Counter(r["_new"] for r in recs)
    collide = sorted(i for i, n in count.items() if n > 1)
    ambiguous = []
    for rec in recs:
        if rec["file"] not in files:
            full = paths.tex(rec["file"])
            files[rec["file"]] = None
            if os.path.exists(full):
                with open(full, encoding="utf-8") as f:
                    files[rec["file"]] = f.read()
        text = files[rec["file"]]
        if text is not None and text.count(rec["anchor"]) == 1 and \
                len(common.anchor_spans(text, rec["anchor"])) > 1:
            cur = {c["id"]: c for c in collect.collect_file(paths.tex(rec["file"]), rec["file"])[0]}
            fix = cur.get(rec["_new"])
            ambiguous.append({"id": rec["_new"], "file": rec["file"], "line": rec["line"], "key": rec["key"],
                              "anchor": rec["anchor"], "new_anchor": fix and fix["anchor"],
                              "new_line": fix and fix["line"]})
    return len(recs), changed, collide, ambiguous


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    common.add_path_args(p)
    args = p.parse_args(argv)
    paths = common.Paths(args)
    n, changed, collide, ambiguous = plan(paths)
    print(json.dumps({"records": n, "changed": len(changed), "unchanged": n - len(changed),
                      "colliding_ids": collide, "anchors_no_longer_unique": ambiguous,
                      "id_changes": changed}, indent=2, ensure_ascii=False))
    if collide:
        print("refused: colliding ids; resolve them first (re-run grounding on those citations)")
        return 1
    fixes = {a["id"]: a for a in ambiguous if a["new_anchor"]}
    if not args.dry_run and (changed or fixes):
        with common.locked_store(paths.store) as store:  # load_store upgrades ids and hashes
            for rec in store["citations"]:
                fix = fixes.get(rec["id"])
                if fix and rec["anchor"] == fix["anchor"]:
                    rec["anchor"], rec["line"] = fix["new_anchor"], fix["new_line"]
        print("rewrote {} ids and {} anchors in {}".format(len(changed), len(fixes), paths.store))
    return 0


if __name__ == "__main__":
    sys.exit(main())
