#!/usr/bin/env python3
"""Record the user's decision that a citation is supported (or undo it).

usage: accept.py ID --by NAME [--note TEXT] [--root R]     accept record ID as grounded
       accept.py ID --undo [--root R]                         back to the checked verdict

The user, not the grounder, decides: the record's verdict becomes `grounded`, its
`assessed` keeps the verdict the check gave (partial, ungrounded), and `accepted`
says who and when ({"by", "date", "note"}). The quote stays the check's and must be
there (an unavailable or quote-less record cannot be accepted). record.py keeps an
acceptance across later runs while the claim is unchanged; a changed claim drops it.
"""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("id")
    p.add_argument("--by", help="who accepted it (the user's name)")
    p.add_argument("--note", default="", help="the user's words, if any")
    p.add_argument("--undo", action="store_true", help="drop the acceptance: back to the checked verdict")
    common.add_path_args(p)
    args = p.parse_args(argv)
    paths = common.Paths(args)
    with common.locked_store(paths.store) as store:
        rec = next((r for r in store["citations"] if r["id"] == args.id), None)
        if rec is None:
            sys.exit("accept.py: no record {}".format(args.id))
        if args.undo:
            if "accepted" not in rec:
                sys.exit("accept.py: {} is not accepted".format(args.id))
            rec["verdict"] = rec.pop("assessed")
            rec.pop("accepted")
            print("{} back to {}".format(args.id, rec["verdict"]))
            return 0
        if not args.by:
            sys.exit("accept.py: --by NAME is required")
        if rec["verdict"] == "grounded" and "accepted" not in rec:
            sys.exit("accept.py: {} is already grounded by the check".format(args.id))
        if not rec.get("quote"):
            sys.exit("accept.py: {} has no quote (verdict {}); only a checked quote can be accepted".format(
                args.id, rec["verdict"]))
        rec.setdefault("assessed", rec["verdict"])
        rec["verdict"] = "grounded"
        rec["accepted"] = {"by": args.by, "date": datetime.date.today().isoformat(), "note": args.note}
        print("{} accepted as grounded by {} (checked: {})".format(args.id, args.by, rec["assessed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
