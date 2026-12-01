import os
import tempfile
import unittest

from reviewdesk import hitl, plantree

HITL = """1. Where to comment
- Paths are relative to the root.
- Rebuild with compile.sh.

2. Read paragraph by paragraph
1. Review section 2.2, pp42-44 (chapters/background/attribution.tex).
2. Review section 2.4, pp44-46 (chapters/background/spectral.tex).

3. Decide
1. Decide p47, the sentence ("a, b") formerly there (chapters/background/optimization.tex:8-23).
   - Earlier runs cut it (see p12 of the notes).
   - Recommended: keep it deleted here.
2. Decide p43, missing sources (chapters/background/attribution.tex:37-38, 51-53): add them?
3. Decide p45-46, the pipeline (chapters/background/spectral.tex:32-43; the note at l.32): what did it do?
4. Decide something with no page and no file.
"""


class HitlTest(unittest.TestCase):
    def setUp(self):
        self.data = hitl.parse(HITL)
        self.items = {i["id"]: i for i in self.data["items"]}

    def test_sections_and_items(self):
        self.assertEqual([(s["number"], s["title"], len(s["items"])) for s in self.data["sections"]],
                         [(1, "Where to comment", 0), (2, "Read paragraph by paragraph", 2), (3, "Decide", 4)])
        self.assertEqual(self.data["sections"][0]["notes"], ["Paths are relative to the root.", "Rebuild with compile.sh."])
        self.assertEqual(list(self.items), ["2.1", "2.2", "3.1", "3.2", "3.3", "3.4"])

    def test_page_ranges(self):
        self.assertEqual(self.items["2.1"]["pages"], [42, 44])
        self.assertEqual(self.items["3.1"]["pages"], [47, 47])
        self.assertEqual(self.items["3.3"]["pages"], [45, 46])
        self.assertIsNone(self.items["3.4"]["pages"])

    def test_file_and_line_references(self):
        self.assertEqual(self.items["2.1"]["refs"], [{"file": "chapters/background/attribution.tex", "lines": []}])
        self.assertEqual(self.items["3.1"]["refs"], [{"file": "chapters/background/optimization.tex", "lines": [[8, 23]]}])
        self.assertEqual(self.items["3.2"]["refs"],
                         [{"file": "chapters/background/attribution.tex", "lines": [[37, 38], [51, 53]]}])
        self.assertEqual(self.items["3.3"]["refs"][0]["lines"], [[32, 43]])
        self.assertEqual(self.items["3.4"]["refs"], [])

    def test_notes_belong_to_their_item(self):
        self.assertEqual(self.items["3.1"]["notes"],
                         ["Earlier runs cut it (see p12 of the notes).", "Recommended: keep it deleted here."])
        self.assertEqual(self.items["3.2"]["notes"], [])
        self.assertEqual(self.items["3.1"]["kind"], "decide")
        self.assertEqual(self.items["3.1"]["line"], 10)


def write(directory, name, text):
    with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
        handle.write(text)


class PlanTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        write(d, "00-root.md", "---\nplan: 00-root\nstatus: live\norder: 0\ntitle: The root -- with: a colon\n"
                               "note: a note\nprose_only:\n  - 'it''s a rule: with a colon'\n  - second\ncwd: ~/x\n---\n\n# Root\n\nBody text.\n")
        write(d, "02-kappa.md", "---\nplan: 02-kappa\nparent: 00-root\nstatus: live\norder: 2\ntitle: Part I\n---\nbody\n")
        write(d, "01-front.md", "---\nplan: 01-front\nparent: 00-root\nstatus: done\norder: 1\ntitle: Front\n---\n")
        write(d, "02-kappa-c2.md", "---\nplan: 02-kappa-c2\nparent: 02-kappa\nstatus: trial\norder: 2\ntitle: Ch. 2\nnote: under review\n---\n\n"
                                  "**Source:** `chapters/bg/bg.tex`, which inputs its files; label `ch:bg` (split d91c5ae).\n")
        write(d, "02-kappa-c1.md", "---\nplan: 02-kappa-c1\nparent: 02-kappa\nstatus: backlog\norder: 1\ntitle: Ch. 1\n---\n\n"
                                  "**Source:** a paragraph in `chapters/intro.tex` (`sec:intro-gap`).\n")
        write(d, "02-kappa-c2-notation.md", "---\nplan: 02-kappa-c2-notation\nstatus: done\ntitle: 2.1\n---\n\n**Source:** `gone.tex`.\n")
        write(d, "03-orphan.md", "---\nplan: 03-orphan\nparent: no-such-node\nstatus: stale\ntitle: Orphan\n---\n")
        write(d, "README.md", "not a plan\n")
        self.tree = plantree.load(d)
        self.nodes = self.tree["nodes"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_front_matter(self):
        with open(os.path.join(self.tmp.name, "00-root.md"), encoding="utf-8") as handle:
            fields, body = plantree.split_front_matter(handle.read())
        self.assertEqual(fields["title"], "The root -- with: a colon")
        self.assertEqual(fields["prose_only"], ["it's a rule: with a colon", "second"])
        self.assertEqual(fields["cwd"], "~/x")
        self.assertTrue(body.startswith("# Root"))
        self.assertEqual(plantree.split_front_matter("no front matter"), ({}, "no front matter"))

    def test_hierarchy_from_parent_keys_in_order(self):
        self.assertEqual(self.tree["roots"], ["00-root"])
        self.assertEqual(self.nodes["00-root"]["children"], ["01-front", "02-kappa", "03-orphan"])
        self.assertEqual(self.nodes["02-kappa"]["children"], ["02-kappa-c1", "02-kappa-c2"])
        self.assertNotIn("README", self.nodes)

    def test_missing_parent_key_falls_back_to_the_id_prefix(self):
        self.assertEqual(self.nodes["02-kappa-c2-notation"]["parent"], "02-kappa-c2")
        self.assertEqual(self.nodes["02-kappa-c2"]["children"], ["02-kappa-c2-notation"])

    def test_status_title_note(self):
        node = self.nodes["02-kappa-c2"]
        self.assertEqual((node["status"], node["title"], node["note"]), ("trial", "Ch. 2", "under review"))

    def test_source_line(self):
        self.assertEqual(self.nodes["02-kappa-c2"]["source"], {"file": "chapters/bg/bg.tex", "label": "ch:bg"})
        self.assertEqual(self.nodes["02-kappa-c1"]["source"], {"file": "chapters/intro.tex", "label": "sec:intro-gap"})
        self.assertIsNone(self.nodes["02-kappa"]["source"])

    def test_resolve_sources_finds_the_label_line(self):
        files = {"chapters/bg/bg.tex": "% head\n\\chapter{Background}\n\\label{ch:bg}\ntext\n",
                 "chapters/intro.tex": "\\section{x}\nno label here\n"}
        plantree.resolve_sources(self.tree, files.get)
        self.assertEqual(self.nodes["02-kappa-c2"]["source"]["line"], 3)
        self.assertEqual(self.nodes["02-kappa-c1"]["source"]["line"], 1)
        self.assertEqual(self.nodes["02-kappa-c1"]["source"]["how"], "file")      # label not in the file
        self.assertTrue(self.nodes["02-kappa-c1"]["source"]["approximate"])
        # its file is gone: it shows its parent's place, and says what it named
        notation = self.nodes["02-kappa-c2-notation"]["source"]
        self.assertEqual((notation["how"], notation["file"], notation["line"], notation["from"]),
                         ("inherited", "chapters/bg/bg.tex", 3, "02-kappa-c2"))
        self.assertEqual(notation["declared"], {"file": "gone.tex", "label": None})

    def test_a_missing_file_with_no_place_to_inherit_stays_missing(self):
        files = {}
        plantree.resolve_sources(self.tree, files.get)
        self.assertTrue(self.nodes["02-kappa-c2-notation"]["source"]["missing"])
        self.assertIsNone(self.nodes["02-kappa"]["source"])


if __name__ == "__main__":
    unittest.main()


class PlainHitlTest(unittest.TestCase):
    def test_sections_and_items_without_numbers(self):
        text = ("Where to comment\n  a note of the section\n\n"
                "Section 2.2\n- Review p4, the first paragraph (sec/a.tex:3).\n  - a note\n- Decide p5 (sec/a.tex:9): keep?\n")
        data = hitl.parse(text)
        self.assertEqual([(s["title"], s["notes"], len(s["items"])) for s in data["sections"]],
                         [("Where to comment", ["a note of the section"], 0), ("Section 2.2", [], 2)])
        first, second = data["items"]
        self.assertEqual((first["kind"], first["pages"], first["notes"], first["refs"][0]["lines"]),
                         ("review", [4, 4], ["a note"], [[3, 3]]))
        self.assertTrue(first["plain"] and len(first["id"]) == 8 and first["id"] != second["id"])
        swapped = hitl.parse(text.replace("Section 2.2", "Section 9"))
        self.assertEqual([i["id"] for i in swapped["items"]], [first["id"], second["id"]])
