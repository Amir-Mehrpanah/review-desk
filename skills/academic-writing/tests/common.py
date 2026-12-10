"""Shared helpers for the academic-writing tests. Run from the skill directory:
python3 -m unittest discover -s tests"""

import json
import re
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
# The critic's files are the separate skill academic-critique; the tests read both skills as one tree.
PARTS = (HOME, HOME.parent / "academic-critique")


class Root:
    """SKILL / rel finds rel in whichever of the two skills holds it."""

    def __truediv__(self, rel):
        return next((d / rel for d in PARTS if (d / rel).exists()), HOME / rel)


SKILL = Root()
RELAY = Path.home() / ".claude" / "skills" / "relay" / "scripts"
sys.path.insert(0, str(RELAY))
import relay  # noqa: E402

TABLE = json.loads((HOME / "routing.json").read_text(encoding="utf-8"))
TABLE["routes"] = TABLE["routes"] + json.loads((PARTS[1] / "routing.json").read_text(encoding="utf-8"))["routes"]

# Folders whose files other build agents write; a missing file there is reported, not failed.
OTHER_AGENTS = ("writer/", "critic/")
# Folders this part of the build owns; a missing file there fails.
OWNED = ("planner/", "blind-reader/", "run/")
ROUTED_TREES = ("planner", "writer", "critic", "blind-reader", "run")
NEVER_ROUTED = ("critic/voice/data/",)

# A rule id is <actor>:<stem>. The stem family names the source of the rule:
# tutorial rules (X, D, C, S, P, N, M, F with optional letter), planning steps ST, plan tests PL,
# reader tests BR, thesis and kappa A, the earlier skills OS, author-study findings AP,
# procedure rules designed for the catalogue G, body-paragraph and transition rules BP and TR
# (reader questions BP-R, TR-R), and rules the user stated directly USER.
# Voice-overlay checks (actor V) use a lower-case family per file, as named in the catalogue: V:shape-1, V:punc-3,
# V:open-2, V:pmeth-1 and so on; each states its measured norm from the reference papers or names the user.
VOICE = r"(?:prot|name|long|shape|punc|para|open|body|close|sole|sopen|sclose|act|claim|def|prior|limit|link|evid|" \
        r"pctx|pgap|pcon|prm|ppw|pdef|pmeth|pres|pint|plim|pcl|ptr|pst|intro|abs|rel|bg|meth|res|disc|eq|thm|fl|thesis)-\d+"
STEM = r"(?:" + VOICE + r"|USER-\d+|(?:BP|TR)-R?\d+|AP-\d+(?:\.\d+)*|(?:ST|PL|BR|OS|SRC|G|A|X|F|M)-\d+[a-z]?|[DCSPN]-[A-Z]?\d+[a-z]?)"
ID_RE = re.compile(r"`([PWCBVO]):(" + STEM + r")`")
ANY_ID_RE = re.compile(r"`([PWCBVO]):([A-Za-z0-9.\-]+)`")


def routed_files():
    out = []
    for group in [TABLE["always"]] + [r["files"] for r in TABLE["routes"]]:
        for rel in group:
            if rel not in out:
                out.append(rel)
    return out


def select(**descriptor):
    norm = relay.normalize_descriptor(descriptor)
    relay.validate_descriptor(TABLE, norm)
    return relay.select_files(TABLE, norm)


def rule_lines(path):
    """{(actor, stem): text} for every rule line of one file."""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*-\s+`([PWCBVO]):([^`]+)`\s*(.*)", line)
        if m:
            found[(m.group(1), m.group(2))] = m.group(3).strip()
    return found


def md_files(tree):
    return sorted(p.relative_to(d).as_posix() for d in PARTS if (d / tree).is_dir() for p in (d / tree).rglob("*.md"))


def report(title, items):
    if items:
        print("\n%s (%d):\n  %s" % (title, len(items), "\n  ".join(items)))
