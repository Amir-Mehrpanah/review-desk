import unittest

from reviewdesk import anchor

TEXT = """\\section{Methods}
VanillaGrad was popularized for convolutional
networks by Simonyan et al.
% a comment
SmoothGrad averages the gradient over noise.
The same sentence appears twice.
Some filler in between.
The same sentence appears twice.
The end."""


class MakeTest(unittest.TestCase):
    def test_quote_and_context(self):
        a = anchor.make(TEXT, "a.tex", 2, 2, "popularized")
        self.assertEqual((a["file"], a["line"], a["end_line"], a["quote"]), ("a.tex", 2, 2, "popularized"))
        self.assertTrue(a["before"].endswith("VanillaGrad was "))
        self.assertTrue(a["after"].startswith(" for convolutional"))

    def test_no_selection_quotes_the_lines(self):
        a = anchor.make(TEXT, "a.tex", 2, 3)
        self.assertEqual(a["quote"], "VanillaGrad was popularized for convolutional\nnetworks by Simonyan et al.")

    def test_selection_at_a_column(self):
        a = anchor.make(TEXT, "a.tex", 6, 6, "same", ch=4)
        self.assertEqual((a["line"], a["start"], a["base"]), (6, TEXT.index("same"), anchor.text_id(TEXT)))
        with self.assertRaises(anchor.AnchorError):
            anchor.make(TEXT, "a.tex", 6, 6, "same", ch=5)

    def test_lines_outside_the_file_are_refused(self):     # no nearest line
        with self.assertRaisesRegex(anchor.AnchorError, "outside"):
            anchor.make(TEXT, "a.tex", 99, 120)

    def test_a_quote_must_occur_exactly_once_on_its_lines(self):   # no first match, no search elsewhere
        with self.assertRaisesRegex(anchor.AnchorError, "2 times"):
            anchor.make(TEXT, "a.tex", 6, 8, "The same sentence")
        with self.assertRaisesRegex(anchor.AnchorError, "does not occur"):
            anchor.make(TEXT, "a.tex", 2, 2, "Simonyan")     # it is on line 3


def placed(new, at):
    """The text an `at` covers in `new`."""
    lines = new.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    return new[starts[at["line"] - 1] + at["ch"]:starts[at["end_line"] - 1] + at["end_ch"]]


class RelocateTest(unittest.TestCase):
    """relocate turns a range the caller carried to the current text (through the journal) into
    the place and the rebased anchor; it finds nothing itself."""

    def test_unchanged_is_exact_and_not_rebased(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "SmoothGrad averages")
        self.assertEqual(anchor.relocate(TEXT, a, a["start"], a["end"]),
                         ({"line": 5, "ch": 0, "end_line": 5, "end_ch": 19, "status": "exact"}, None))

    def test_lines_inserted_above(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "SmoothGrad averages")
        new = "new first line\nand a second\n" + TEXT
        shift = len(new) - len(TEXT)
        at, rebased = anchor.relocate(new, a, a["start"] + shift, a["end"] + shift)
        self.assertEqual(at, {"line": 7, "ch": 0, "end_line": 7, "end_ch": 19, "status": "moved"})
        self.assertEqual((rebased["base"], rebased["line"], rebased["quote"]), (anchor.text_id(new), 7, "SmoothGrad averages"))
        self.assertEqual(new[rebased["start"]:rebased["end"]], "SmoothGrad averages")
        # read again (no change since): still moved from the line it was commented on
        again = anchor.relocate(new, rebased, rebased["start"], rebased["end"])
        self.assertEqual((again[0]["status"], again[1]), ("moved", None))

    def test_the_range_is_the_one_given_never_a_search(self):
        old = "intro\nRobust \\cite{a}.\nmiddle\nAgain \\cite{a} here.\n"
        a = anchor.make(old, "a.tex", 2, 2, "\\cite{a}", ch=7)
        at, rebased = anchor.relocate(old, a, a["start"], a["end"])
        self.assertEqual(at["line"], 2)
        later = old.index("\\cite{a}", a["end"])     # the same words elsewhere: only if the caller says so
        self.assertEqual(anchor.relocate(old, a, later, later + len("\\cite{a}"))[0]["line"], 4)

    def test_an_empty_range_stays_on_its_line(self):
        at, _ = anchor.relocate(TEXT, anchor.make_range(TEXT, "a.tex", 20, 20), 20, 20)
        self.assertEqual((at["line"], at["end_line"]), (at["line"], at["line"]))

    def test_unplaced_and_removed_are_statuses_without_a_range(self):
        self.assertEqual(anchor.unplaced()["status"], "unplaced")
        self.assertEqual(anchor.removed()["status"], "removed")


class PlaceQuoteTest(unittest.TestCase):
    """The place Claude states after editing the commented text: verbatim, exactly once, on those lines."""

    def test_the_quote_on_its_lines(self):
        a = anchor.place_quote(TEXT, "a.tex", "averages the gradient", 5)
        self.assertEqual((a["line"], a["end_line"], a["orig_line"], a["base"]), (5, 5, 5, anchor.text_id(TEXT)))
        self.assertEqual(TEXT[a["start"]:a["end"]], "averages the gradient")
        self.assertEqual(anchor.relocate(TEXT, a, a["start"], a["end"])[0]["status"], "exact")
        two = anchor.place_quote(TEXT, "a.tex", "convolutional\nnetworks", 2, 3)
        self.assertEqual((two["line"], two["end_line"]), (2, 3))

    def test_not_there_or_twice_fails(self):
        with self.assertRaisesRegex(anchor.AnchorError, "does not occur"):
            anchor.place_quote(TEXT, "a.tex", "averages the gradient", 4)
        with self.assertRaisesRegex(anchor.AnchorError, "does not occur"):
            anchor.place_quote(TEXT, "a.tex", "convolutional\nnetworks", 2)     # runs past the lines
        with self.assertRaisesRegex(anchor.AnchorError, "2 times"):
            anchor.place_quote(TEXT, "a.tex", "The same sentence", 6, 8)
        with self.assertRaisesRegex(anchor.AnchorError, "outside"):
            anchor.place_quote(TEXT, "a.tex", "x", 40)


class OccurrencesTest(unittest.TestCase):
    def test_verbatim_only(self):
        self.assertEqual(anchor.occurrences(TEXT, "The same sentence"), [(6, 6), (8, 8)])
        self.assertEqual(anchor.occurrences(TEXT, "convolutional\nnetworks"), [(2, 3)])
        self.assertEqual(anchor.occurrences(TEXT, "convolutional networks"), [])


class LineMapTest(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(anchor.line_map("a\nb\nc", "a\nb\nc"), [0, 1, 2, 3])

    def test_insert_and_delete(self):
        # current: a NEW b c   published: a b c
        self.assertEqual(anchor.line_map("a\nb\nc", "a\nNEW\nb\nc"), [0, 1, 0, 2, 3])
        # current: a c   published: a b c
        self.assertEqual(anchor.line_map("a\nb\nc", "a\nc"), [0, 1, 3])

    def test_a_changed_line_has_no_mapping(self):   # no nearby line stands in for it
        self.assertEqual(anchor.line_map("a\nb\nc", "a\nB!\nc"), [0, 1, 0, 3])


if __name__ == "__main__":
    unittest.main()
