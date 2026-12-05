import gzip
import os
import tempfile
import unittest

from reviewdesk import synctex

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "sample.synctex")
SYNC_JS = os.path.join(HERE, "..", "reviewdesk", "static", "js", "sync.js")


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.data = synctex.parse(FIXTURE)
        self.index = synctex.Index(self.data)

    def test_files_are_relative_and_outside_files_dropped(self):
        self.assertEqual(sorted(self.data["files"]), ["main.tex", "sec/a.tex"])
        self.assertEqual(len(self.data["pages"]), 2)

    def test_late_tagged_material_is_folded_into_real_text(self):
        """The fixture's first output line starts with a record tagged with the
        paragraph's end (a.tex line 6) and holds a math node tagged with the
        shipout line (main.tex line 10); neither becomes a span of its own."""
        on_page_1 = {(self.data["files"][f], line) for f, line in
                     zip(self.data["pages"][0][0::6], self.data["pages"][0][1::6])}
        self.assertEqual(on_page_1, {("sec/a.tex", 3), ("sec/a.tex", 4), ("sec/a.tex", 5)})
        self.assertEqual(self.index.inverse(1, 73, 95), {"file": "sec/a.tex", "line": 3})
        self.assertEqual(self.index.inverse(1, 123, 95), {"file": "sec/a.tex", "line": 3})

    def test_gz_gives_the_same_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.synctex.gz")
            with open(FIXTURE, "rb") as src, gzip.open(path, "wb") as dst:
                dst.write(src.read())
            self.assertEqual(synctex.parse(path), self.data)

    def test_forward_exact_line(self):
        rects = self.index.forward("sec/a.tex", 3)
        self.assertEqual(len(rects), 1)
        rect = rects[0]
        self.assertEqual(rect["page"], 1)
        self.assertAlmostEqual(rect["x"], 72.0, places=1)       # 4736286 sp = 1 in
        self.assertAlmostEqual(rect["y"], 90.0, places=1)       # baseline 100 bp, height 10 bp
        self.assertAlmostEqual(rect["h"], 12.0, places=1)       # height 10 + depth 2
        self.assertAlmostEqual(rect["x"] + rect["w"], 152.0, places=0)  # up to where line 4 starts

    def test_forward_line_split_over_two_output_lines(self):
        rects = self.index.forward("sec/a.tex", 4)
        self.assertEqual([round(r["y"]) for r in rects], [90, 110])
        self.assertTrue(all(r["page"] == 1 for r in rects))

    def test_forward_is_the_exact_line_only(self):
        """A line that typeset nothing has no place: no later or earlier line stands in."""
        for line in (1, 6, 7, 8, 50):
            self.assertEqual(self.index.forward("sec/a.tex", line), [])
        self.assertEqual({r["line"] for r in self.index.forward("sec/a.tex", 9)}, {9})

    def test_forward_unknown_file(self):
        self.assertEqual(self.index.forward("nope.tex", 1), [])

    def test_inverse(self):
        self.assertEqual(self.index.inverse(1, 100, 95), {"file": "sec/a.tex", "line": 3})
        self.assertEqual(self.index.inverse(1, 200, 95), {"file": "sec/a.tex", "line": 4})
        self.assertEqual(self.index.inverse(1, 200, 115), {"file": "sec/a.tex", "line": 5})
        self.assertEqual(self.index.inverse(2, 100, 116), {"file": "main.tex", "line": 12})

    def test_inverse_outside_every_box_is_no_place(self):
        """A point that no box holds maps to no source line: no nearest box."""
        self.assertIsNone(self.index.inverse(1, 100, 300))
        self.assertIsNone(self.index.inverse(1, 10, 95))

    def test_inverse_bad_page(self):
        self.assertIsNone(self.index.inverse(3, 10, 10))
        self.assertIsNone(self.index.inverse(0, 1, 1))

    def test_round_trip(self):
        for line in (3, 4, 5, 9):
            for rect in self.index.forward("sec/a.tex", line):
                hit = self.index.inverse(rect["page"], rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2)
                self.assertEqual(hit, {"file": "sec/a.tex", "line": line})

    def test_lines_is_every_forward_answer(self):
        """Index.lines (what the page downloads) holds exactly forward's answer for every line."""
        lines = self.index.lines()
        for name, by_line in lines.items():
            for line, rects in by_line.items():
                self.assertEqual(self.index.forward(name, line),
                                 [{"page": r[0], "line": line, "x": r[1], "y": r[2], "w": r[3], "h": r[4]} for r in rects])
        self.assertEqual(self.index.forward("sec/a.tex", 50), [])
        self.assertEqual(self.index.forward("nope.tex", 1), [])

    def test_the_page_has_no_lookup_of_its_own(self):
        """static/js/sync.js only reads the server's answers: no box search, no sorting rule."""
        with open(SYNC_JS) as handle:
            js = handle.read().split("export class LabelIndex")[0]
        for rule in ("inverse(", ".sort(", "byFile", "unit, rects"):
            self.assertNotIn(rule, js)


if __name__ == "__main__":
    unittest.main()
