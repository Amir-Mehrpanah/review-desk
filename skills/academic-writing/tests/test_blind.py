"""The blind reader never receives anything outside blind-reader/, and the reader files hold no plan."""

import itertools
import re
import unittest

from common import SKILL, TABLE, md_files, select

UNITS = list(TABLE["dimensions"]["unit"])


class Blind(unittest.TestCase):
    def test_read_resolves_only_reader_files(self):
        for unit in UNITS:
            with self.subTest(unit=unit):
                files = select(actor="blind-reader", step="read", unit=unit)
                self.assertTrue(files)
                self.assertTrue(all(f.startswith("blind-reader/") and f != "blind-reader/compare.md" for f in files), files)

    def test_extra_dimensions_add_nothing(self):
        # Workflow code never adds them; even if it did, no route may match.
        dims = TABLE["dimensions"]
        for dim in dims:
            if dim in ("actor", "step", "unit", "run_step"):  # run_step: orchestrating-session calls, no actor
                continue
            for value, unit in itertools.product(dims[dim], UNITS):
                files = select(actor="blind-reader", step="read", unit=unit, **{dim: value})
                self.assertEqual(files, select(actor="blind-reader", step="read", unit=unit), (dim, value))

    def test_compare_is_separate(self):
        self.assertEqual(select(actor="blind-reader", step="compare"), ["blind-reader/compare.md"])

    def test_reader_questions_name_no_hidden_role_and_no_example_answer(self):
        hidden = re.compile(r"\b(goal|angle|point-first|point-last|paragraph_role|sentence_role|shape)\b", re.I)
        for rel in md_files("blind-reader"):
            if rel.endswith("compare.md"):
                continue
            text = (SKILL / rel).read_text(encoding="utf-8")
            self.assertIsNone(hidden.search(text), rel)
            self.assertNotIn("Example", text, rel)


if __name__ == "__main__":
    unittest.main()
