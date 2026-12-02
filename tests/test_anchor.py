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


REMOVED_DELETED = {"status": "removed", "reason": "its text was deleted"}
REMOVED_GONE = {"status": "removed", "reason": "its text is no longer in the file"}


def placed(new, at):
    """The text an `at` covers in `new`."""
    lines = new.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    return new[starts[at["line"] - 1] + at["ch"]:starts[at["end_line"] - 1] + at["end_ch"]]


class RelocateTest(unittest.TestCase):
    """The range's edges are mapped through the diff from the anchor's base text
    (as in Overleaf); never searched for."""

    def test_unchanged_is_exact_and_not_rebased(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "SmoothGrad averages")
        self.assertEqual(anchor.relocate(TEXT, a, TEXT),
                         ({"line": 5, "ch": 0, "end_line": 5, "end_ch": 19, "status": "exact"}, None))

    def test_lines_inserted_above(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "SmoothGrad averages")
        new = "new first line\nand a second\n" + TEXT
        at, rebased = anchor.relocate(new, a, TEXT)
        self.assertEqual(at, {"line": 7, "ch": 0, "end_line": 7, "end_ch": 19, "status": "moved"})
        self.assertEqual((rebased["base"], rebased["line"], rebased["quote"]), (anchor.text_id(new), 7, "SmoothGrad averages"))
        self.assertEqual(new[rebased["start"]:rebased["end"]], "SmoothGrad averages")
        # read again (no change since): still moved from the line it was commented on
        self.assertEqual(anchor.relocate(new, rebased, new)[0]["status"], "moved")

    def test_lines_deleted_above(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = "\n".join(TEXT.split("\n")[2:])
        at, _ = anchor.relocate(new, a, TEXT)
        self.assertEqual((at["line"], at["status"]), (3, "moved"))

    def test_multi_line_quote_moves_as_a_block(self):
        a = anchor.make(TEXT, "a.tex", 2, 3)
        new = "x\n" + TEXT
        at, _ = anchor.relocate(new, a, TEXT)
        self.assertEqual((at["line"], at["end_line"], at["status"]), (3, 4, "moved"))

    def test_an_edit_inside_keeps_the_comment_on_its_text(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = "intro\n" + TEXT.replace("averages the gradient over noise", "averages the gradients over Gaussian noise")
        at, rebased = anchor.relocate(new, a, TEXT)
        self.assertEqual((at["line"], at["status"]), (6, "moved"))
        self.assertEqual(placed(new, at), "SmoothGrad averages the gradients over Gaussian noise.")
        self.assertEqual(rebased["quote"], "SmoothGrad averages the gradients over Gaussian noise.")

    def test_an_insertion_inside_extends_and_one_at_an_edge_stays_outside(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "averages the gradient")
        inside = TEXT.replace("averages the gradient", "averages the noisy gradient")
        self.assertEqual(placed(inside, anchor.relocate(inside, a, TEXT)[0]), "averages the noisy gradient")
        beside = TEXT.replace("averages the gradient over", "averages the gradient carefully over")
        at, rebased = anchor.relocate(beside, a, TEXT)
        self.assertEqual((at["status"], rebased["quote"]), ("exact", "averages the gradient"))
        before = TEXT.replace("SmoothGrad averages", "SmoothGrad, which, averages")
        self.assertEqual(placed(before, anchor.relocate(before, a, TEXT)[0]), "averages the gradient")

    def test_text_deleted_inside_shrinks_the_range(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = TEXT.replace("the gradient over noise", "the noise")
        self.assertEqual(placed(new, anchor.relocate(new, a, TEXT)[0]), "SmoothGrad averages the noise.")

    def test_a_partial_deletion_keeps_the_rest(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = TEXT.replace("SmoothGrad averages ", "")
        at, _ = anchor.relocate(new, a, TEXT)
        self.assertEqual((placed(new, at), at["status"]), ("the gradient over noise.", "exact"))

    def test_an_edited_edge_goes_to_the_edge_of_its_replacement(self):
        a = anchor.make(TEXT, "a.tex", 5, 5, "SmoothGrad averages the gradient")
        new = TEXT.replace("SmoothGrad averages the gradient", "VarGrad averages the variance")
        self.assertEqual(placed(new, anchor.relocate(new, a, TEXT)[0]), "VarGrad averages the variance")

    def test_rewrapped_text_stays(self):
        a = anchor.make(TEXT, "a.tex", 2, 3)
        new = TEXT.replace("convolutional\nnetworks", "convolutional networks")
        at, _ = anchor.relocate(new, a, TEXT)
        self.assertEqual(placed(new, at), "VanillaGrad was popularized for convolutional networks by Simonyan et al.")

    def test_deleted_text_is_removed(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = TEXT.replace("SmoothGrad averages the gradient over noise.\n", "")
        self.assertEqual(anchor.relocate(new, a, TEXT), (REMOVED_DELETED, None))

    def test_text_replaced_as_a_whole_is_removed(self):
        a = anchor.make(TEXT, "a.tex", 5, 5)
        new = TEXT.replace("SmoothGrad averages the gradient over noise.", "Completely different words here now!")
        self.assertEqual(anchor.relocate(new, a, TEXT)[0], REMOVED_DELETED)

    def test_the_same_words_elsewhere_never_attract_the_anchor(self):
        # the quoted \cite on one line is replaced, the same \cite stays on a later
        # line: the comment stays on its own (edited) text or goes, never jumps there
        old = "intro\nRobust \\cite{adebayo_sanity_2018}.\nmiddle\nAgain \\cite{adebayo_sanity_2018} here.\n"
        a = anchor.make(old, "a.tex", 2, 2, "\\cite{adebayo_sanity_2018}", ch=7)
        new = old.replace("Robust \\cite{adebayo_sanity_2018}", "Robust \\cite{cadamuro_debugging_2016}")
        at, _ = anchor.relocate(new, a, old)
        self.assertEqual((at["line"], placed(new, at)), (2, "\\cite{cadamuro_debugging_2016}"))
        gone = old.replace("Robust \\cite{adebayo_sanity_2018}.\n", "")
        self.assertEqual(anchor.relocate(gone, a, old), (REMOVED_DELETED, None))

    def test_duplicate_lines_keep_their_own_comment(self):
        second = anchor.make(TEXT, "a.tex", 8, 8)
        first = anchor.make(TEXT, "a.tex", 6, 6)
        new = "one more line\n" + TEXT
        self.assertEqual(anchor.relocate(new, second, TEXT)[0]["line"], 9)
        self.assertEqual(anchor.relocate(new, first, TEXT)[0]["line"], 7)
        # an edit of the first copy keeps its comment there and leaves the second one
        new = TEXT.replace("The same sentence appears twice.\nSome", "The same sentence appears once.\nSome")
        self.assertEqual(anchor.relocate(new, second, TEXT)[0]["status"], "exact")
        at, _ = anchor.relocate(new, first, TEXT)
        self.assertEqual((at["line"], placed(new, at)), (6, "The same sentence appears once."))


class PlaceQuoteTest(unittest.TestCase):
    """The place Claude states after editing the commented text: verbatim, exactly once, on those lines."""

    def test_the_quote_on_its_lines(self):
        a = anchor.place_quote(TEXT, "a.tex", "averages the gradient", 5)
        self.assertEqual((a["line"], a["end_line"], a["orig_line"], a["base"]), (5, 5, 5, anchor.text_id(TEXT)))
        self.assertEqual(TEXT[a["start"]:a["end"]], "averages the gradient")
        self.assertEqual(anchor.relocate(TEXT, a, TEXT)[0]["status"], "exact")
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


class LegacyAnchorTest(unittest.TestCase):
    """An anchor without a base: kept only where before + quote + after occurs exactly once."""

    @staticmethod
    def legacy(text, line, quote=None):
        a = anchor.make(text, "a.tex", line, line, quote)
        for key in ("base", "start", "end"):
            a.pop(key)
        return a

    def test_unique_context_is_placed_and_rebased(self):
        a = self.legacy(TEXT, 5)
        new = "x\n" + TEXT
        at, rebased = anchor.relocate(new, a)
        self.assertEqual((at["line"], at["status"]), (6, "moved"))
        self.assertEqual((rebased["base"], new[rebased["start"]:rebased["end"]]),
                         (anchor.text_id(new), "SmoothGrad averages the gradient over noise."))

    def test_changed_or_repeated_context_is_removed(self):
        a = self.legacy(TEXT, 5)
        new = TEXT.replace("averages the gradient", "averages the gradients")
        self.assertEqual(anchor.relocate(new, a), (REMOVED_GONE, None))
        self.assertEqual(anchor.relocate(TEXT + "\n" + TEXT, a)[0], REMOVED_GONE)

    def test_a_base_that_is_not_kept_counts_as_legacy(self):
        a = anchor.make(TEXT, "a.tex", 9, 9)
        self.assertEqual(anchor.relocate("zzz\nqqq", a, None)[0], REMOVED_GONE)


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
