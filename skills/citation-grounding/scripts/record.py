#!/usr/bin/env python3
"""Merge verified records into cited_papers/grounding.json, atomically and under a lock.

usage: record.py V.json [--root R] [--latex L]
V.json is verify.py's --out file; only its `records` (the passed ones) are merged, and each is
checked again here (record schema and every check of checks.py); one failure merges nothing.
A record replaces the stored one with the same id, and drops every other stored record of the
same file and key whose anchor locates the same \\cite occurrence (a stale record of a sentence
that changed and was grounded again under a new id). Afterwards every stored record whose cite is
gone is dropped: its file is missing, or its anchor no longer occurs in the file, or no \\cite
of its key is left in the file. An anchor occurs where it matches with each \\cite's key list
ignored (common.anchor_spans), so removing another key from a \\cite keeps this key's record.
A record whose claim changed but whose cite remains is kept; the review desk shows it as stale. A stored record the user accepted (accept.py) keeps its
acceptance when a new record of the same id and claim arrives with a quote. Finally `papers` entries that are neither in the bib nor
candidates (fetch.py --candidate-bib) and that no record cites are pruned, and a candidate whose
key is now in the bib loses its candidate fields.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import checks  # noqa: E402
import collect  # noqa: E402


def load(paths, rel, cache):
    if rel not in cache:
        full = paths.tex(rel)
        if not os.path.exists(full):
            cache[rel] = None
        else:
            with open(full, encoding="utf-8") as f:
                text = f.read()
            cache[rel] = (text, {c["key"] for c in collect.collect_file(full, rel)[0]})
    return cache[rel]


def cite_exists(paths, rec, cache):
    got = load(paths, rec["file"], cache)
    return got is not None and rec["key"] in got[1] and bool(common.anchor_spans(got[0], rec["anchor"]))


def cite_position(paths, rec, cache):
    """Offset in the current file of the \\cite holding rec's key inside its anchor (the anchor
    must occur once, key lists not counting), or None."""
    got = load(paths, rec["file"], cache)
    spans = common.anchor_spans(got[0], rec["anchor"]) if got else []
    if len(spans) != 1:
        return None
    pos, end = spans[0]
    live = collect.blank_comments(got[0])[pos:end]
    for m in collect.CITE.finditer(live):
        if rec["key"] in {k.strip() for k in m.group(1).split(",")}:
            return pos + m.start()
    return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("verified")
    common.add_path_args(p)
    args = p.parse_args(argv)
    paths = common.Paths(args)
    with open(args.verified, encoding="utf-8") as f:
        new = json.load(f).get("records", [])
    ctx, bad = checks.Context(paths), []
    for rec in new:
        reasons = checks.check_record_schema(rec)
        if not reasons:
            page, _, more = checks.check_citation(ctx, rec)
            reasons += more
            if not more and page != rec["page"]:
                reasons.append("page differs from the quote's page")
        if reasons:
            bad.append({"id": rec.get("id"), "reasons": reasons})
    if bad:
        print(json.dumps({"refused": bad}, indent=2, ensure_ascii=False))
        return 1
    cache = {}
    with common.locked_store(paths.store) as store:
        by_id = {r["id"]: r for r in store["citations"]}
        def at(r):
            pos = cite_position(paths, r, cache)
            return None if pos is None else (r["file"], r["key"], pos)
        new_at = {at(r) for r in new} - {None}
        new_ids = {r["id"] for r in new}
        superseded = [i for i, r in by_id.items() if i not in new_ids and at(r) in new_at]
        for i in superseded:
            del by_id[i]
        for rec in new:
            old = by_id.get(rec["id"])
            # the user's acceptance (accept.py) outlives a re-check of the same claim
            if old and old.get("accepted") and old.get("claim_sha256") == rec.get("claim_sha256") and rec.get("quote"):
                rec["assessed"] = rec["verdict"] if rec["verdict"] != "grounded" else old.get("assessed", "grounded")
                if rec["verdict"] != "grounded":
                    rec["verdict"] = "grounded"
                    rec["accepted"] = old["accepted"]
            by_id[rec["id"]] = rec
        kept = [r for r in by_id.values() if cite_exists(paths, r, cache)]
        dropped = len(by_id) - len(kept)
        kept.sort(key=lambda r: (r["file"], r["line"], r["key"]))
        store["citations"] = kept
        cited = {r["key"] for r in kept}
        pruned = []
        for key, paper in list(store["papers"].items()):
            if key in ctx.bib:
                paper.pop("candidate", None)
                paper.pop("candidate_bib", None)
            elif not paper.get("candidate") and key not in cited:
                del store["papers"][key]
                pruned.append(key)
    print("merged {}, dropped {} stale superseded and {} whose cite is gone, stored {}{}".format(
        len(new), len(superseded), dropped, len(kept),
        "; pruned papers not in the bib: " + " ".join(sorted(pruned)) if pruned else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
