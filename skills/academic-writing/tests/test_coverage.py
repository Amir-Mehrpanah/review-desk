"""Every markdown file is routed, every routed file exists, and the declared empty cells add nothing."""

import unittest

from common import (NEVER_ROUTED, OTHER_AGENTS, OWNED, ROUTED_TREES, SKILL, md_files, report,
                    routed_files, select)


class Reachability(unittest.TestCase):
    def test_every_markdown_file_is_routed(self):
        routed = set(routed_files())
        orphans = [rel for tree in ROUTED_TREES for rel in md_files(tree)
                   if rel not in routed and not rel.startswith(NEVER_ROUTED)]
        self.assertEqual(orphans, [], "markdown files no route reaches")

    def test_owned_routed_files_exist(self):
        missing = [rel for rel in routed_files() if rel.startswith(OWNED) and not (SKILL / rel).is_file()]
        self.assertEqual(missing, [])

    def test_other_routed_files_exist(self):
        missing = [rel for rel in routed_files() if not rel.startswith(OWNED) and not (SKILL / rel).is_file()]
        if missing:
            report("routed files not yet written by the other build agents", missing)
            if all(rel.startswith(OTHER_AGENTS) for rel in missing):
                self.skipTest("%d routed files belong to other agents and are not written yet" % len(missing))
        self.assertEqual(missing, [])

    def test_routed_files_are_markdown_under_known_trees(self):
        for rel in routed_files():
            self.assertTrue(rel.endswith(".md"), rel)
            self.assertIn(rel.split("/")[0], ROUTED_TREES, rel)


def extra(base, **more):
    """Files a dimension adds to a base descriptor."""
    return set(select(**dict(base, **more))) - set(select(**base))


class EmptyCells(unittest.TestCase):
    """Cells of the grid declared empty: giving the dimension selects nothing more."""

    def test_position_of_part_and_section_selects_nothing(self):
        for unit in ("part", "section"):
            for position in ("opening", "body", "closing", "sole"):
                for base in ({"actor": "planner", "step": "decompose", "unit": unit},
                             {"actor": "critic", "step": "plan", "unit": unit},
                             {"actor": "critic", "step": "rules", "unit": unit}):
                    with self.subTest(base=base, position=position):
                        self.assertEqual(extra(base, position=position), set())

    def test_genre_thesis_selects_nothing_outside_the_voice_note(self):
        bases = [{"actor": "planner", "step": s, "unit": u} for s in ("angles", "decompose")
                 for u in ("document", "part", "section", "paragraph", "sentence")]
        bases += [{"actor": "writer", "step": s, "unit": u} for s in ("draft", "revise") for u in ("sentence", "paragraph")]
        bases += [{"actor": "critic", "step": s, "unit": u} for s in ("plan", "rules", "claims", "math")
                  for u in ("document", "part", "section", "paragraph", "sentence")]
        for base in bases:
            with self.subTest(base=base):
                self.assertEqual(extra(base, genre="thesis"), set())
        self.assertEqual(extra({"actor": "critic", "step": "voice", "voice": "author", "unit": "paragraph"}, genre="thesis"),
                         {"critic/voice/genre-thesis-note.md"})

    def test_planner_paragraph_roles_without_a_file(self):
        base = {"actor": "planner", "step": "decompose", "unit": "paragraph"}
        for role in ("roadmap", "conclusion", "statement"):
            with self.subTest(role=role):
                self.assertEqual(extra(base, paragraph_role=role), set())

    def test_caption_voice_adds_only_the_float_checks(self):
        base = {"actor": "critic", "step": "voice", "voice": "author", "unit": "paragraph"}
        self.assertEqual(extra(base, paragraph_role="caption"), {"critic/voice/floats.md"})

    def test_writer_part_roles_other_than_title_and_abstract(self):
        base = {"actor": "writer", "step": "draft", "unit": "paragraph"}
        for role in ("introduction", "background", "related-work", "method", "results",
                     "discussion", "conclusion", "appendix"):
            with self.subTest(role=role):
                self.assertEqual(extra(base, part_role=role), set())

    def test_voice_title_appendix_and_whole_units(self):
        base = {"actor": "critic", "step": "voice", "voice": "author", "unit": "paragraph"}
        for role in ("title", "appendix"):
            with self.subTest(role=role):
                self.assertEqual(extra(base, part_role=role), set())
        for unit in ("document", "part"):
            with self.subTest(unit=unit):
                self.assertEqual(select(actor="critic", step="voice", voice="author", unit=unit),
                                 ["critic/protocol.md", "critic/voice/protocol.md", "critic/voice/wording.md",
                                  "critic/voice/punctuation.md"])

    def test_voice_selects_nothing_without_voice_author(self):
        self.assertEqual(select(actor="critic", step="voice", unit="paragraph"), ["critic/protocol.md"])


class WorkedExamples(unittest.TestCase):
    """The file lists of the catalogue's worked examples, with the user's decisions applied."""

    def test_writer_opening_sentence_of_gap_paragraph(self):
        self.assertEqual(select(actor="writer", step="draft", unit="sentence", position="opening",
                                parent_position="body", sentence_role="prior-work", paragraph_role="gap",
                                shape="point-last", part_role="introduction", genre="paper"),
                         ["writer/common.md", "writer/unit/sentence-order.md", "writer/unit/sentence-core.md",
                          "writer/unit/sentence-words.md", "writer/position/sentence-opening.md",
                          "writer/position/paragraph-body.md", "writer/shape/point-last.md", "writer/role/sentence/prior-work.md",
                          "writer/role/paragraph/gap.md", "writer/genre/paper.md", "writer/step/draft.md"])

    def test_planner_method_section(self):
        self.assertEqual(select(actor="planner", step="decompose", unit="section", position="body",
                                part_role="method", genre="paper", math="yes"),
                         ["planner/common.md", "planner/unit/section.md", "planner/unit/section-layout.md",
                          "planner/consult.md", "planner/role/part/method.md",
                          "planner/position/paragraph-body.md", "planner/genre/paper.md", "planner/genre/math.md"])

    def test_planner_angles_gets_angle_rules(self):
        self.assertIn("planner/angles.md", select(actor="planner", step="angles", unit="paragraph"))
        self.assertNotIn("planner/angles.md", select(actor="planner", step="decompose", unit="paragraph"))

    def test_blind_reader_paragraph(self):
        self.assertEqual(select(actor="blind-reader", step="read", unit="paragraph"), ["blind-reader/paragraph.md"])

    def test_writer_with_voice_gets_wording_and_punctuation(self):
        files = select(actor="writer", step="draft", unit="paragraph", voice="author")
        self.assertEqual([f for f in files if f.startswith("critic/")],
                         ["critic/voice/wording.md", "critic/voice/punctuation.md"])

    def test_punctuation_rates_only_on_units_with_a_rate(self):
        base = dict(actor="critic", step="voice", voice="author")
        self.assertNotIn("critic/voice/punctuation.md", select(unit="sentence", **base))
        for unit in ("paragraph", "section", "part", "document"):
            self.assertIn("critic/voice/punctuation.md", select(unit=unit, **base))


if __name__ == "__main__":
    unittest.main()
