import gzip
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import synctex

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "sample.synctex")
SYNC_JS = os.path.join(HERE, "..", "reviewdesk", "static", "js", "sync.js")

QUERIES = {
    "forward": [["sec/a.tex", 3], ["sec/a.tex", 4], ["sec/a.tex", 5], ["sec/a.tex", 6], ["sec/a.tex", 50],
                ["sec/a.tex", 1], ["main.tex", 12], ["main.tex", 1], ["nope.tex", 1]],
    "inverse": [[1, 100, 95], [1, 200, 95], [1, 200, 115], [1, 100, 115], [2, 100, 116], [2, 100, 95],
                [1, 100, 300], [1, 10, 95], [3, 10, 10], [0, 1, 1]],
}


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

    def test_forward_falls_to_next_line_with_output_then_previous(self):
        self.assertEqual(self.index.forward("sec/a.tex", 6)[0]["line"], 9)
        self.assertEqual(self.index.forward("sec/a.tex", 6)[0]["page"], 2)
        self.assertEqual(self.index.forward("sec/a.tex", 50)[0]["line"], 9)
        self.assertEqual(self.index.forward("sec/a.tex", 1)[0]["line"], 3)

    def test_forward_unknown_file(self):
        self.assertEqual(self.index.forward("nope.tex", 1), [])

    def test_inverse(self):
        self.assertEqual(self.index.inverse(1, 100, 95), {"file": "sec/a.tex", "line": 3})
        self.assertEqual(self.index.inverse(1, 200, 95), {"file": "sec/a.tex", "line": 4})
        self.assertEqual(self.index.inverse(1, 200, 115), {"file": "sec/a.tex", "line": 5})
        self.assertEqual(self.index.inverse(2, 100, 116), {"file": "main.tex", "line": 12})

    def test_inverse_outside_any_box_takes_the_nearest(self):
        self.assertEqual(self.index.inverse(1, 100, 300), {"file": "sec/a.tex", "line": 4})
        self.assertEqual(self.index.inverse(1, 10, 95), {"file": "sec/a.tex", "line": 3})

    def test_inverse_bad_page(self):
        self.assertIsNone(self.index.inverse(3, 10, 10))
        self.assertIsNone(self.index.inverse(0, 1, 1))

    def test_round_trip(self):
        for line in (3, 4, 5, 9):
            for rect in self.index.forward("sec/a.tex", line):
                hit = self.index.inverse(rect["page"], rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2)
                self.assertEqual(hit, {"file": "sec/a.tex", "line": line})

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_browser_lookup_agrees_with_python(self):
        """static/js/sync.js must answer every query as synctex.Index does."""
        script = """
import { SyncIndex } from %s;
import fs from 'node:fs';
const [data, queries] = JSON.parse(fs.readFileSync(0, 'utf8'));
const ix = new SyncIndex(data);
console.log(JSON.stringify({
  forward: queries.forward.map(([f, l]) => ix.forward(f, l)),
  inverse: queries.inverse.map(([p, x, y]) => ix.inverse(p, x, y)),
}));
""" % json.dumps("file://" + os.path.abspath(SYNC_JS))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "run.mjs")
            with open(path, "w") as handle:
                handle.write(script)
            proc = subprocess.run(["node", path], input=json.dumps([self.data, QUERIES]).encode(),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        got = json.loads(proc.stdout.decode())
        want = {"forward": [self.index.forward(f, l) for f, l in QUERIES["forward"]],
                "inverse": [self.index.inverse(p, x, y) for p, x, y in QUERIES["inverse"]]}
        self.assertEqual(got, want)


if __name__ == "__main__":
    unittest.main()
