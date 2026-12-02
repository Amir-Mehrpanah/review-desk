import contextlib
import io
import json
import os
import tempfile
import unittest

from reviewdesk import cli, hitl, store, util

DOC = {
    "notes": ["Branch trial-20."],
    "sections": [
        {"title": "Section 1.2.3", "notes": ["new"], "items": [
            {"id": "c1-p1", "kind": "review", "text": "Paragraph 1.", "notes": ["one"],
             "where": [{"file": "intro.tex", "lines": [3, 4], "anchor": "Explainability methods have", "page": 35}],
             "base": "49d1379^", "options": ["keep", "cut"], "recommended": "keep"},
            {"id": "c1-p2", "kind": "decide", "text": "Paragraph 2.",
             "where": [{"file": "intro.tex", "lines": [8, 8], "anchor": "nowhere to be found"}]},
        ]},
        {"title": "Other", "items": [
            {"id": "c2", "kind": "check", "text": "No place."},
            {"id": "c3", "kind": "mark", "text": "Twice.", "where": [{"file": "intro.tex", "anchor": "same line"}]},
            {"id": "c4", "kind": "approve", "text": "Missing file.", "where": [{"file": "gone.tex", "lines": [1, 2], "anchor": "x"}]},
        ]},
    ],
}
INTRO = "\\section{Intro}\nfirst\nsome text\nmore\n\nExplainability methods have been studied\non images.\nsame line\nsame line\n"


def copy():
    return json.loads(json.dumps(DOC))


class JsonLoadTest(unittest.TestCase):
    def test_shape(self):
        data = hitl.parse_json(copy())
        self.assertEqual([s["title"] for s in data["sections"]], ["Section 1.2.3", "Other"])
        self.assertEqual(data["sections"][0]["items"], ["c1-p1", "c1-p2"])
        item = data["items"][0]
        self.assertEqual((item["kind"], item["base"], item["recommended"], item["options"]), ("review", "49d1379^", "keep", ["keep", "cut"]))
        self.assertEqual(item["refs"], [{"file": "intro.tex", "lines": [[3, 4]]}])
        self.assertEqual(item["pages"], [35, 35])
        self.assertEqual(data["items"][2]["where"], [])
        self.assertIsNone(data["items"][2]["pages"])

    def test_load_chooses_by_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.json")
            with open(path, "w") as f:
                json.dump(DOC, f)
            self.assertEqual(hitl.load(path)["items"][0]["id"], "c1-p1")
            txt = os.path.join(tmp, "h.txt")
            with open(txt, "w") as f:
                f.write("1. Decide\n1. Decide p3 (a.tex:4).\n")
            self.assertEqual(hitl.load(txt)["items"][0]["id"], "1.1")
            with open(path, "w") as f:
                f.write("{broken")
            with self.assertRaisesRegex(hitl.HitlError, "not valid JSON"):
                hitl.load(path)


class JsonValidationTest(unittest.TestCase):
    def fails(self, change, pattern):
        doc = copy()
        change(doc)
        with self.assertRaisesRegex(hitl.HitlError, pattern):
            hitl.parse_json(doc)

    def test_missing_required_field_names_the_item(self):
        self.fails(lambda d: d["sections"][0]["items"][1].pop("kind"), 'item "c1-p2" .*missing required field "kind"')
        self.fails(lambda d: d["sections"][0]["items"][0].pop("text"), 'item "c1-p1" .*"text"')
        self.fails(lambda d: d["sections"][1]["items"][0].pop("id"), 'section 2 item 1: missing required field "id"')
        self.fails(lambda d: d["sections"][0]["items"][0]["where"][0].pop("file"), 'item "c1-p1".*where 1: missing required field "file"')

    def test_duplicate_id(self):
        self.fails(lambda d: d["sections"][1]["items"][0].update(id="c1-p1"), 'item "c1-p1" \\(section 2 item 1\\): duplicate id, also used by section 1 item 1')

    def test_bad_values(self):
        self.fails(lambda d: d["sections"][0]["items"][0].update(kind="ponder"), "kind must be one of")
        self.fails(lambda d: d["sections"][0]["items"][0]["where"][0].update(lines=[5, 2]), "lines must be")
        self.fails(lambda d: d.pop("sections"), "sections")


class AnchorResolveTest(unittest.TestCase):
    def setUp(self):
        self.data = hitl.parse_json(copy())
        self.warnings = hitl.resolve(self.data, lambda name: INTRO if name == "intro.tex" else None)
        self.items = {i["id"]: i for i in self.data["items"]}

    def test_anchor_must_occur_verbatim(self):
        data = hitl.parse_json(copy())
        rewrapped = INTRO.replace("Explainability methods have", "Explainability\n   methods  have")
        hitl.resolve(data, lambda name: rewrapped if name == "intro.tex" else None)
        place = data["items"][0]["where"][0]
        self.assertEqual((place["anchor_status"], place["how"], place["lines"]), ("not found", "lost", None))

    def test_anchor_sets_the_line_range(self):
        place = self.items["c1-p1"]["where"][0]
        self.assertEqual(place["lines"], [6, 7])          # anchor line, span of the stated lines kept
        self.assertEqual((place["how"], place["anchor_status"], place["moved_from"]), ("anchor", "found", [3, 4]))
        self.assertEqual(self.items["c1-p1"]["refs"], [{"file": "intro.tex", "lines": [[6, 7]]}])

    def test_not_found_ambiguous_or_missing_file_is_lost_and_its_lines_never_place_it(self):
        lost = lambda i: {k: v for k, v in self.items[i]["where"][0].items() if k in ("how", "anchor_status", "lines", "stated_lines")}
        self.assertEqual(lost("c1-p2"), {"how": "lost", "anchor_status": "not found", "lines": None, "stated_lines": [8, 8]})
        self.assertEqual(lost("c3"), {"how": "lost", "anchor_status": "ambiguous", "lines": None, "stated_lines": None})
        self.assertEqual(lost("c4"), {"how": "lost", "anchor_status": "no file", "lines": None, "stated_lines": [1, 2]})
        self.assertEqual(self.items["c4"]["refs"], [{"file": "gone.tex", "lines": []}])
        self.assertEqual(len(self.warnings), 3)
        self.assertTrue(any('"c1-p2"' in w and "anchor lost" in w and "not found" in w for w in self.warnings))
        self.assertFalse(any("using lines" in w for w in self.warnings))
        self.assertTrue(any('"c3"' in w and "found 2 times" in w for w in self.warnings))

    def test_text_items_are_left_alone(self):
        data = hitl.parse("1. Decide\n1. Decide p3 (a.tex:4).\n")
        self.assertEqual(hitl.resolve(data, lambda name: "x"), [])


class VerdictTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = store.Store(self.tmp.name, "p")

    def tearDown(self):
        self.tmp.cleanup()

    def test_approve_is_queued_and_withdraw_takes_it_back(self):
        thread = self.st.verdict("Ann", "c1-p1", "approve", "", "Paragraph 1.")
        self.assertEqual(thread["anchor"], {"type": "hitl", "item": "c1-p1", "text": "Paragraph 1."})
        self.assertEqual(thread["messages"][-1]["verdict"], "approve")
        queue = self.st.queue()
        self.assertEqual([(q["thread"], q["verdict"], q["text"]) for q in queue], [(thread["id"], "approve", "Approved.")])
        self.assertEqual(store.item_verdict([self.st.thread(thread["id"])])["verdict"], "approve")
        again = self.st.verdict("Ann", "c1-p1", "withdraw")
        self.assertEqual(again["id"], thread["id"])          # the same thread
        self.assertEqual(self.st.queue(), [])
        self.assertTrue(self.st.queue("done")[0]["withdrawn"])
        self.assertIsNone(store.item_verdict([self.st.thread(thread["id"])]))
        with self.assertRaisesRegex(store.StoreError, "no verdict"):
            self.st.verdict("Ann", "c1-p1", "withdraw")

    def test_revise_needs_feedback_and_is_answered_by_claude(self):
        with self.assertRaisesRegex(store.StoreError, "feedback"):
            self.st.verdict("Ann", "c1-p2", "revise", "  ")
        thread = self.st.verdict("Ann", "c1-p2", "revise", "Shorter, please.")
        self.assertEqual(self.st.queue()[0]["verdict"], "revise")
        self.st.reply(thread["id"], store.CLAUDE, "Done.")
        self.assertEqual(self.st.queue(), [])
        v = store.item_verdict([self.st.thread(thread["id"])])
        self.assertEqual((v["verdict"], v["text"], v["answered"]), ("revise", "Shorter, please.", True))
        with self.assertRaisesRegex(store.StoreError, "verdict must be"):
            self.st.verdict("Ann", "c1-p2", "maybe")

    def test_queue_show_prints_the_verdict_and_the_item_with_its_places(self):
        bundle_dir = os.path.join(self.tmp.name, "bundles", "p", "20260101T000000Z")
        os.makedirs(bundle_dir)
        data = hitl.parse_json(copy())
        hitl.resolve(data, lambda name: INTRO if name == "intro.tex" else None)
        util.write_json(os.path.join(bundle_dir, "hitl.json"), data)
        util.write_json(os.path.join(bundle_dir, "manifest.json"), {"project": "p", "bundle_id": "20260101T000000Z"})
        with open(os.path.join(self.tmp.name, "bundles", "p", "current"), "w") as f:
            f.write("20260101T000000Z\n")
        thread = self.st.verdict("Ann", "c1-p1", "revise", "Cut the last clause.", "Paragraph 1.")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--data", self.tmp.name, "queue", "list"]), 0)
            self.assertEqual(cli.main(["--data", self.tmp.name, "queue", "show", "p", thread["id"]]), 0)
        text = out.getvalue()
        self.assertIn("hitl c1-p1  [revise]", text)
        self.assertIn("verdict: revise by Ann: Cut the last clause.", text)
        self.assertIn("hitl item c1-p1 (review): Paragraph 1.", text)
        self.assertIn('where: intro.tex:6-7 (p 35) anchor "Explainability methods have" (found)', text)
        self.assertIn("base: 49d1379^", text)
        self.assertIn("option: keep  (recommended)", text)


if __name__ == "__main__":
    unittest.main()
