import tempfile
import unittest

from reviewdesk import journal

D = journal.DELETED


def entry(before, after, ops, kind="editor"):
    return {"file": "a.tex", "before": before, "after": after, "ops": ops, "by": {"kind": kind}}


class ApplyTest(unittest.TestCase):
    def test_apply(self):
        self.assertEqual(journal.apply_ops("hello world", []), "hello world")
        self.assertEqual(journal.apply_ops("hello world", [[0, 5, "bye"], [11, 0, "!"]]), "bye world!")
        self.assertEqual(journal.apply_ops("abcdef", [[1, 1, "X"], [3, 2, ""]]), "aXcf")

    def test_out_of_range(self):
        for ops in ([[7, 0, "x"]], [[3, 9, ""]], [[-1, 0, "x"]], [[2, 2, "x"], [3, 0, "y"]], [[1, 0]], [[1, -1, ""]]):
            with self.assertRaises(ValueError):
                journal.apply_ops("abcdef", ops)


class MapTest(unittest.TestCase):
    def test_before_shifts(self):
        self.assertEqual(journal.map_range(10, 15, [[2, 0, "abc"]]), (13, 18))
        self.assertEqual(journal.map_range(10, 15, [[2, 4, ""]]), (6, 11))
        self.assertEqual(journal.map_range(10, 15, [[2, 3, "xy"]]), (9, 14))

    def test_after_no_change(self):
        self.assertEqual(journal.map_range(10, 15, [[15, 0, "abc"]]), (10, 15))
        self.assertEqual(journal.map_range(10, 15, [[15, 4, "z"]]), (10, 15))

    def test_insert_at_start_goes_before(self):
        self.assertEqual(journal.map_range(10, 15, [[10, 0, "abc"]]), (13, 18))

    def test_inside_changes_extent(self):
        self.assertEqual(journal.map_range(10, 20, [[12, 0, "abc"]]), (10, 23))
        self.assertEqual(journal.map_range(10, 20, [[12, 3, ""]]), (10, 17))
        self.assertEqual(journal.map_range(10, 20, [[12, 3, "x"]]), (10, 18))

    def test_exact_replace(self):
        self.assertEqual(journal.map_range(10, 15, [[10, 5, "new text"]]), (10, 18))
        self.assertEqual(journal.map_range(10, 15, [[0, 2, ""], [10, 5, "xy"]]), (8, 10))

    def test_deleted(self):
        self.assertEqual(journal.map_range(10, 15, [[10, 5, ""]]), D)
        self.assertEqual(journal.map_range(10, 15, [[8, 10, ""]]), D)
        self.assertEqual(journal.map_range(10, 15, [[8, 10, ""]]), D)        # contained in a pure deletion
        self.assertEqual(journal.map_range(10, 15, [[8, 4, ""], [12, 6, ""]]), D)

    def test_inside_a_replaced_span_maps_onto_the_replacement(self):
        self.assertEqual(journal.map_range(10, 15, [[8, 10, "zzz"]]), (8, 11))
        self.assertEqual(journal.map_range(10, 15, [[10, 10, "zzz"]]), (10, 13))
        text = "A. First paragraph. B."
        s = text.index("paragraph")
        ops = [[3, 16, "New sentence."]]
        a, b = journal.map_range(s, s + 9, ops)
        self.assertEqual(journal.apply_ops(text, ops)[a:b], "New sentence.")

    def test_straddle_keeps_surviving_text(self):
        self.assertEqual(journal.map_range(10, 20, [[8, 4, "XY"]]), (8, 18))    # cut at the start: covers XY
        self.assertEqual(journal.map_range(10, 20, [[18, 4, "XY"]]), (10, 20))  # cut at the end: covers XY
        self.assertEqual(journal.map_range(10, 20, [[8, 4, ""]]), (8, 16))
        self.assertEqual(journal.map_range(10, 20, [[18, 4, ""]]), (10, 18))

    def test_multiple_ops(self):
        ops = [[0, 0, "ab"], [5, 1, ""], [12, 0, "Q"], [30, 2, "z"]]
        self.assertEqual(journal.map_range(10, 20, ops), (11, 22))
        text = "0123456789" + "ABCDEFGHIJ" + "k" * 20
        out = journal.apply_ops(text, ops)
        s, e = journal.map_range(10, 20, ops)
        self.assertEqual(out[s:e], "AB" + "Q" + "CDEFGHIJ")

    def test_text_preserved(self):
        text = "The quick brown fox jumps over the lazy dog"
        ops = [[0, 4, "A"], [10, 5, "red"], [20, 0, "very "]]
        start = text.index("fox")
        s, e = journal.map_range(start, start + 3, ops)
        self.assertEqual(journal.apply_ops(text, ops)[s:e], "fox")

    def test_bad_range(self):
        with self.assertRaises(ValueError):
            journal.map_range(5, 3, [])


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.j = journal.Journal(self.tmp.name, "p")

    def test_chain(self):
        self.assertEqual(self.j.chain("a.tex", "A", "A"), [])
        self.assertIsNone(self.j.chain("a.tex", "A", "C"))
        self.j.append(entry("A", "B", [[0, 0, "x"]]))
        self.j.append(entry("B", "C", [[1, 1, ""]], kind="session"))
        self.j.append(dict(entry("X", "Y", []), file="b.tex"))
        chain = self.j.chain("a.tex", "A", "C")
        self.assertEqual([(e["before"], e["after"]) for e in chain], [("A", "B"), ("B", "C")])
        self.assertTrue(chain[0]["time"])
        self.assertIsNone(self.j.chain("a.tex", "C", "A"))
        self.assertIsNone(self.j.chain("a.tex", "X", "Y"))        # another file
        self.assertIsNone(self.j.chain("a.tex", "A", "Z"))

    def test_branches_and_cycles(self):
        self.j.append(entry("A", "B", []))
        self.j.append(entry("B", "A", []))
        self.j.append(entry("A", "C", []))
        self.j.append(entry("C", "D", []))
        self.assertEqual(len(self.j.chain("a.tex", "A", "D")), 2)

    def test_append_checks(self):
        with self.assertRaises(ValueError):
            self.j.append(dict(entry("A", "B", []), by={"kind": "nobody"}))
        with self.assertRaises(ValueError):
            self.j.append(dict(entry("A", "B", [[5, 0, "x"]]), text="abc"))
        self.assertEqual(self.j.entries(), [])

    def test_map_through_chain(self):
        self.j.append(entry("A", "B", [[0, 0, "12345"]]))
        self.j.append(entry("B", "C", [[15, 5, ""]]))
        chain = self.j.chain("a.tex", "A", "C")
        self.assertEqual(journal.map_through(10, 15, chain), D)
        self.assertEqual(journal.map_through(5, 9, chain), (10, 14))
        self.assertEqual(journal.map_through(10, 14, []), (10, 14))
        self.assertEqual(journal.map_through(10, 14, chain), D)


if __name__ == "__main__":
    unittest.main()


class TransformTest(unittest.TestCase):
    A = "0123456789"

    def merged(self, client, disk):
        b = self.A
        for ops in disk:
            b = journal.apply_ops(b, ops)
        steps, conflicts = journal.transform(self.A, client, disk)
        out = b
        for ops in steps:
            out = journal.apply_ops(out, ops)
        return out, steps, conflicts

    def test_disjoint_before_and_after(self):
        out, steps, conflicts = self.merged([[[1, 1, "XX"]]], [[[6, 2, ""]]])
        self.assertEqual(out, "0XX234589")
        self.assertEqual(steps, [[[1, 1, "XX"]]])
        out, steps, conflicts = self.merged([[[8, 1, "Z"]]], [[[2, 0, "abc"]]])
        self.assertEqual(out, "01abc234567Z9")
        self.assertEqual(steps, [[[11, 1, "Z"]]])
        self.assertEqual(conflicts, [])

    def test_adjacent_is_not_a_conflict(self):
        out, steps, conflicts = self.merged([[[2, 2, "XY"]]], [[[4, 2, "ab"]]])
        self.assertEqual(out, "01XYab6789")
        self.assertEqual(conflicts, [])
        out, _, conflicts = self.merged([[[4, 0, "X"]]], [[[0, 4, ""]]])
        self.assertEqual(out, "X456789")
        self.assertEqual(conflicts, [])

    def test_overlap_keeps_the_clients_text_over_the_union(self):
        out, steps, conflicts = self.merged([[[2, 4, "XX"]]], [[[4, 4, "yyyy"]]])
        self.assertEqual(out, "01XX6789")
        self.assertEqual(steps, [[[2, 6, "XX67"]]])
        self.assertEqual(conflicts, [(2, 6)])

    def test_insertion_inside_a_deleted_span(self):
        out, _, conflicts = self.merged([[[5, 0, "X"]]], [[[3, 4, ""]]])
        self.assertEqual(out, "01234X56789")   # the editor keeps its text over the span
        self.assertEqual(conflicts, [(3, 8)])

    def test_same_offset_insertions_keep_both_disk_first(self):
        out, steps, conflicts = self.merged([[[3, 0, "C"]]], [[[3, 0, "D"]]])
        self.assertEqual(out, "012DC3456789")
        self.assertEqual(steps, [[[4, 0, "C"]]])
        self.assertEqual(conflicts, [])

    def test_identical_change_is_not_repeated(self):
        out, steps, conflicts = self.merged([[[2, 2, "X"]]], [[[2, 2, "X"]]])
        self.assertEqual(out, "01X456789")
        self.assertEqual(steps, [[]])
        self.assertEqual(conflicts, [])

    def test_several_ops_each_side(self):
        client = [[[0, 1, "a"], [4, 2, "bb"], [9, 1, "c"]]]
        disk = [[[2, 1, "DD"], [5, 3, ""]]]
        out, steps, conflicts = self.merged(client, disk)
        self.assertEqual(out, "a1DD3bb678c")
        self.assertEqual(conflicts, [(5, 9)])

    def test_several_steps_each_side(self):
        client = [[[0, 0, "<"]], [[11, 0, ">"]]]          # the second on the text the first made
        disk = [[[5, 1, "five"]], [[0, 2, ""]]]
        out, steps, conflicts = self.merged(client, disk)
        self.assertEqual(out, "<234" + "five" + "6789>")
        self.assertEqual(conflicts, [])

    def test_a_later_step_inside_an_earlier_conflict(self):
        client = [[[2, 4, "XXXX"]], [[3, 1, "-"]]]
        disk = [[[4, 4, "yy"]]]
        out, steps, conflicts = self.merged(client, disk)
        self.assertEqual(out, "01X-XX6789")
        self.assertEqual(conflicts, [(2, 8)])

    def test_out_of_range(self):
        with self.assertRaises(ValueError):
            journal.transform(self.A, [[[11, 0, "x"]]], [])
