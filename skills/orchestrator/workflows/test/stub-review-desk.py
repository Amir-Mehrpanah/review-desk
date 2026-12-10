#!/usr/bin/env python3
"""Stand-in for the review desk's `plan add-node`, with its interface, for the dry run:

  stub-review-desk.py --config CFG plan add-node PROJECT --file F --line N --parent ID

CFG is JSON {"projects": {PROJECT: {"latex_root", "plan_dir"}}}; F is relative to latex_root. The paragraph whose
first line is N (1-based) gets the marker `% plan: <ID>-p<n>` above it and a plan file; prints the new id. Refuses,
with a message and exit 1, a line that is not the first line of a paragraph or a paragraph that already has a node.
"""
import json
import os
import re
import sys


def main(argv):
    if len(argv) < 5 or argv[0] != "--config" or argv[2:4] != ["plan", "add-node"]:
        print("usage: --config CFG plan add-node PROJECT --file F --line N --parent ID")
        return 2
    cfg = json.load(open(argv[1], encoding="utf-8"))
    project, rest = argv[4], argv[5:]
    opt = dict(zip(rest[::2], rest[1::2]))
    p = cfg["projects"].get(project)
    if not p:
        print("no project " + project)
        return 1
    path = os.path.join(p["latex_root"], opt["--file"])
    lines = open(path, encoding="utf-8").read().splitlines()
    i = int(opt["--line"]) - 1
    if not (0 <= i < len(lines)) or not lines[i].strip() or lines[i].lstrip().startswith("%"):
        print("line %s is not the first line of a paragraph" % opt["--line"])
        return 1
    prev = lines[i - 1].strip() if i > 0 else ""
    if re.match(r"^%\s*plan:", prev):
        print("the paragraph at line %s already has a plan node" % opt["--line"])
        return 1
    if prev and not prev.startswith("\\"):
        print("line %s is not the first line of a paragraph" % opt["--line"])
        return 1
    parent, plans = opt["--parent"], p["plan_dir"]
    if not os.path.isfile(os.path.join(plans, parent + ".md")):
        print("no plan node " + parent)
        return 1
    n = 1
    while os.path.exists(os.path.join(plans, "%s-p%d.md" % (parent, n))):
        n += 1
    nid = "%s-p%d" % (parent, n)
    lines.insert(i, "% plan: " + nid)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    title = " ".join(lines[i + 1].split())[:60]
    with open(os.path.join(plans, nid + ".md"), "w", encoding="utf-8") as f:
        f.write("---\nplan: %s\nproject: %s\nparent: %s\nstatus: trial\norder: %d\ntitle: p%d -- %s\nplace: marker\n---\n\n"
                "A paragraph of `%s`, placed by its marker `%% plan: %s` in the source.\n" % (nid, project, parent, n, n, title, parent, nid))
    print(nid)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
