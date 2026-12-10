#!/usr/bin/env python3
"""Check grounding candidates mechanically before they are recorded.

usage:
  verify.py --collected C.json --candidates R.json|DIR --out V.json [--fill-unavailable]
  verify.py --quote KEY "passage" [--candidate-bib FILE]   one quote against one paper (a
                                       grounding agent's self-check; FILE for a new key)
  verify.py --show ID --collected C.json   one collected citation and its paper's paths (for an agent)

C.json is collect.py's output; R.json a JSON list of agent results, or a directory of files
<id>.json each holding one result, each exactly {id, verdict, quote, explanation}. Every check in checks.py runs on each candidate (schema, key,
stale, paper identity, quote by two independent methods, bibliography/heading/reference-line
rejection, explanation). A record passes only when every check passes; nothing is judged here.
--fill-unavailable adds an `unavailable` candidate for each collected citation whose paper is
missing or fails the identity check and that has no candidate; its explanation names the paper's
`reason` and the sources fetch.py tried (papers[key].tried), and how to place the PDF by hand.
Output V.json: {"records": [passed records], "failed": [{id, key, reasons}],
"located": [{id, page, offset}]}; exit 1 when any candidate failed (re-ask its agent once).
"""
import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402
import common  # noqa: E402


def load_candidates(path):
    """A JSON list file, or a directory whose *.json files each hold one agent result.
    A file that is not valid JSON becomes a candidate that fails the schema check."""
    if os.path.isdir(path):
        out = []
        for name in sorted(os.listdir(path)):
            if name.endswith(".json"):
                try:
                    with open(os.path.join(path, name), encoding="utf-8") as f:
                        out.append(json.load(f))
                except ValueError:
                    out.append({"id": name[:-5], "invalid": "not valid JSON"})
        return out
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else None


WHY = {
    "paywalled": "The paper appears to be paywalled: no open-access copy is listed, only the publisher's.",
    "no-open-copy-found": "No open-access copy of the paper was found.",
    "download-blocked": "A copy was found online but its download was refused.",
    "not-a-pdf": "The cited source is a web page, not a PDF.",
    "identity-mismatch": "Every PDF found was a different work or version than the bib entry.",
    "book": "The work is a book (bib type book or online) and no PDF of it was found.",
    "no-identifier": "The bib entry has no arXiv id, url or DOI, and no exact-title match was found.",
}


def _clause(text):
    """One clause with no sentence break inside (the explanation allows at most 3 sentences)."""
    return re.sub(r"[.!?]+(\s|$)", r",\1", " ".join(str(text).split())).rstrip(", ")


def unavailable_explanation(key, paper, why_not):
    """1 to 3 sentences, at most 600 characters: why there is no copy, what fetch tried, what to do."""
    paper = paper or {}
    tried = paper.get("tried") or []
    if why_not not in ("no PDF", "key not in the bib"):  # a PDF is there but is another work
        first = "The PDF at cited_papers/{}.pdf is not the cited work ({}).".format(key, _clause(why_not))
        todo = "Replace it with the cited paper and rerun fetch."
        tried = []
    elif paper.get("reason") in WHY:
        first, todo = WHY[paper["reason"]], "Place the PDF as cited_papers/{}.pdf and rerun fetch.".format(key)
    else:
        first = "No usable copy of the cited paper ({}) and no fetch attempts are recorded.".format(_clause(why_not))
        todo = "Run fetch.py --retry-missing, or place the PDF as cited_papers/{}.pdf and rerun fetch.".format(key)
    items = ["{}{} - {}".format(_clause(t.get("source", "")),  # detail only when it is a url or DOI
                                " " + _clause(t["detail"]) if "/" in t.get("detail", "") else "",
                                _clause(t.get("outcome", ""))) for t in tried]
    for n in range(len(items), -1, -1):
        listed = items[:n] + (["and {} more".format(len(items) - n)] if n < len(items) else [])
        text = " ".join([first] + (["Tried " + "; ".join(listed) + "."] if items else []) + [todo])
        if len(text) <= checks.MAX_EXPLANATION:
            return text
    return " ".join([first, todo])[:checks.MAX_EXPLANATION]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--collected")
    p.add_argument("--candidates")
    p.add_argument("--out")
    p.add_argument("--fill-unavailable", action="store_true")
    p.add_argument("--quote", nargs=2, metavar=("KEY", "PASSAGE"))
    p.add_argument("--show", metavar="ID")
    p.add_argument("--candidate-bib", help="with --quote: bib holding a key not in the project bib")
    common.add_path_args(p)
    args = p.parse_args(argv)
    paths = common.Paths(args)
    ctx = checks.Context(paths)

    if args.quote:
        key, quote = args.quote
        bib = dict(common.parse_bib(os.path.expanduser(args.candidate_bib)) if args.candidate_bib else {},
                   **ctx.bib)
        why_not = checks.identity(paths.pdf(key), bib.get(key))
        if why_not:
            page, offset, reasons = None, None, ["paper not usable: " + why_not]
        else:
            page, offset, reasons = checks.check_quote(paths, key, quote, bib[key].get("title", ""))
        print(json.dumps({"found": not reasons, "page": page, "offset": offset, "reasons": reasons}))
        return 0 if not reasons else 1

    if args.show:
        with open(args.collected, encoding="utf-8") as f:
            cite = next((c for c in json.load(f)["citations"] if c["id"] == args.show), None)
        if cite is None:
            print(json.dumps({"error": "no collected citation with id " + args.show}))
            return 1
        key = cite["key"]
        print(json.dumps(dict(cite, text=paths.text(key), pdf=paths.pdf(key),
                              paper_problem=checks.identity(paths.pdf(key), ctx.bib.get(key))),
                         indent=2, ensure_ascii=False))
        return 0

    if not (args.collected and args.out):
        p.error("--collected and --out are required")
    with open(args.collected, encoding="utf-8") as f:
        cites = {c["id"]: c for c in json.load(f)["citations"]}
    cands = []
    if args.candidates:
        cands = load_candidates(args.candidates)
        if cands is None:
            p.error("--candidates must be a JSON list file or a directory of one-object .json files")
    if args.fill_unavailable:
        seen = {c.get("id") for c in cands if isinstance(c, dict)}
        papers = common.load_store(paths.store)["papers"]
        for cid, cite in cites.items():
            why_not = checks.identity(paths.pdf(cite["key"]), ctx.bib.get(cite["key"]))
            if cid not in seen and why_not:
                cands.append({"id": cid, "verdict": "unavailable", "quote": "",
                              "explanation": unavailable_explanation(cite["key"], papers.get(cite["key"]),
                                                                     why_not)})
    records, failed, located = [], [], []
    for cand in cands:
        reasons = checks.check_agent_schema(cand)
        cite = cites.get(cand.get("id")) if isinstance(cand, dict) else None
        if cite is None:
            failed.append({"id": cand.get("id") if isinstance(cand, dict) else None, "key": None,
                           "reasons": reasons + ["id is not a collected citation"]})
            continue
        if reasons:
            failed.append({"id": cite["id"], "key": cite["key"], "reasons": reasons})
            continue
        rec = {k: cite[k] for k in ("id", "file", "line", "anchor", "key", "claim", "claim_sha256")}
        rec.update({"verdict": cand["verdict"], "quote": cand["quote"].strip(), "page": None,
                    "explanation": cand["explanation"].strip(),
                    "checked": datetime.date.today().isoformat()})
        page, offset, reasons = checks.check_citation(ctx, rec)
        rec["page"] = page
        if reasons:
            failed.append({"id": rec["id"], "key": rec["key"], "reasons": reasons})
        else:
            records.append(rec)
            located.append({"id": rec["id"], "page": page, "offset": offset})
    common.write_json_atomic(os.path.abspath(args.out),
                             {"records": records, "failed": failed, "located": located})
    print(json.dumps({"passed": len(records), "failed": failed}, indent=2, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
