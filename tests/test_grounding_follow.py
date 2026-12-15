"""Grounding marks followed through the edit journal (grounding.Marks, follow.Followed): placed by
one search of the anchor, then mapped forward; a reworded sentence keeps its mark."""
import os
import tempfile
import unittest
from unittest import mock

from reviewdesk import anchor, grounding, journal

TEXT = "\\section{Intro}\nFaults are found by their content~\\cite{lap19}.\nTail.\n"
RECORD = {"id": "r1", "file": "a.tex", "line": 2, "anchor": "found by their content~\\cite{lap19}", "key": "lap19",
          "claim": "Faults are found by their content~\\cite{lap19}."}


class MarksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.journal = journal.Journal(self.tmp, "p")
        os.makedirs(self.journal.dir)
        self.text = TEXT
        self.place()

    def place(self, against="build"):
        marks = grounding.Marks(self.tmp, "p")
        out = grounding.find_cite(RECORD, self.text, against, marks, "a.tex")
        marks.save()
        return out

    def edit(self, ops):
        new = journal.apply_ops(self.text, ops)
        self.journal.append({"file": "a.tex", "before": anchor.text_id(self.text), "after": anchor.text_id(new),
                             "ops": ops, "by": {"kind": "session", "thread": "t"}})
        self.text = new

    def at(self, words):
        return self.text.index(words), len(words)

    def test_first_place_by_search(self):
        out = self.place()
        self.assertEqual((out["rule"], out["line"]), ("a", 2))

    def test_rewrite_of_sentence_keeps_mark(self):
        self.edit([[*self.at("found by their content"), "detected from what they say"]])
        out = self.place()
        self.assertEqual((out["rule"], out["line"]), ("a", 2))
        self.assertTrue(out["stale"])   # the claim changed: still flagged, but placed

    def test_insertion_before_shifts(self):
        self.edit([[16, 0, "New line one.\nNew line two.\n"]])
        out = self.place()
        self.assertEqual((out["rule"], out["line"]), ("a", 4))

    def test_deleting_the_cite_is_lost(self):
        self.edit([[*self.at("~\\cite{lap19}"), ""]])
        out = self.place()
        self.assertEqual(out["rule"], "c")
        self.assertEqual(out["anchor_status"], "no cite in anchor")

    def test_deleting_the_sentence_is_lost(self):
        self.edit([[*self.at("Faults are found by their content~\\cite{lap19}.\n"), ""]])
        out = self.place()
        self.assertEqual((out["rule"], out["anchor_status"]), ("c", "deleted"))

    def test_stored_position_never_searches(self):
        self.edit([[*self.at("Faults"), "Errors"]])
        with mock.patch.object(grounding, "_pattern", wraps=grounding._pattern) as pattern:
            out = self.place()
        self.assertEqual(out["rule"], "a")
        self.assertNotIn(mock.call(RECORD["anchor"], False), pattern.call_args_list)

    def test_no_rule_b_for_stored_position(self):
        # the sentence is deleted and the key cited elsewhere: rule b would place it there
        self.edit([[*self.at("Faults are found by their content~\\cite{lap19}.\n"), ""]])
        self.edit([[len(self.text), 0, "Other~\\cite{lap19}.\n"]])
        self.assertEqual(self.place()["rule"], "c")

    def test_disk_side_follows_unjournaled_write(self):
        self.place("disk")
        self.text = self.text.replace("Faults are", "Faults, we find, are")   # not journaled: reconcile
        out = self.place("disk")
        self.assertEqual((out["rule"], out["line"]), ("a", 2))
        self.assertIn("r1@disk", grounding.Marks(self.tmp, "p").records)


if __name__ == "__main__":
    unittest.main()
