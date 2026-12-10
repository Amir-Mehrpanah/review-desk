"""No skill file depends on the build's research files or carries incident-specific material."""

import re
import unittest

from common import SKILL, md_files

TREES = ("planner", "writer", "critic", "blind-reader", "run")
RESEARCH = re.compile(r"research/|catalogue-proposal|user-decisions|research-tutorials|research-author-positions")
DATE = re.compile(r"\b(19|20)\d\d-\d\d-\d\d\b")
PAPER_LABEL = re.compile(r"\b[Pp]aper [A-E]\b")


def skill_files():
    out = ["SKILL.md", "routing.json", "planner/goal-tree.schema.json", "planner/angle.schema.json"]
    for tree in TREES:
        out += [rel for rel in md_files(tree) if not rel.startswith("critic/voice/data/")]
    return [rel for rel in out if (SKILL / rel).is_file()]


class Neutral(unittest.TestCase):
    def test_no_reference_to_research_files(self):
        bad = [rel for rel in skill_files() if RESEARCH.search((SKILL / rel).read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def test_no_dates(self):
        bad = [rel for rel in skill_files() if DATE.search((SKILL / rel).read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def test_no_paper_labels_outside_the_voice_overlay(self):
        bad = [rel for rel in skill_files() if not rel.startswith("critic/voice/")
               and PAPER_LABEL.search((SKILL / rel).read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
