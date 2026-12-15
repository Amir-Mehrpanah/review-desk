import os
import tempfile
import unittest

from reviewdesk import anchor, hitl, journal

OLD = "\\section{A}\nIntro line.\nWith Papers we answer this.\nTail.\n"
ANCHOR = "With Papers we answer this."


def doc():
    return hitl.parse_json({"sections": [{"title": "S", "items": [
        {"id": "i1", "kind": "review", "text": "T", "where": [{"file": "a.tex", "anchor": ANCHOR}]}]}]})


class PlacesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.journal = journal.Journal(self.tmp, "p")
        os.makedirs(self.journal.dir)
        self.text = OLD
        self.pl = hitl.Places(self.tmp, "p")
        self.resolve()

    def resolve(self):
        self.pl = hitl.Places(self.tmp, "p")
        data = doc()
        hitl.resolve(data, lambda n: self.text if n == "a.tex" else None, self.pl)
        self.pl.save()
        return data["items"][0]["where"][0]

    def edit(self, ops):
        new = journal.apply_ops(self.text, ops)
        self.journal.append({"file": "a.tex", "before": anchor.text_id(self.text), "after": anchor.text_id(new),
                             "ops": ops, "by": {"kind": "session", "thread": "t"}})
        self.text = new

    def covered(self, place):
        rec = self.pl.records["i1#0"]
        return self.text[rec["start"]:rec["end"]]

    def test_first_resolve_searches(self):
        place = self.resolve()
        self.assertEqual((place["how"], place["lines"]), ("anchor", [3, 3]))

    def test_rewrite_keeps_place_on_new_text(self):
        at = OLD.index(ANCHOR)
        self.edit([[at, len(ANCHOR), "We now say something else entirely."]])
        place = self.resolve()
        self.assertEqual((place["how"], place["lines"]), ("anchor", [3, 3]))
        self.assertEqual(self.covered(place), "We now say something else entirely.")

    def test_insertion_before_shifts(self):
        self.edit([[0, 0, "New first line.\n"]])
        place = self.resolve()
        self.assertEqual(place["lines"], [4, 4])
        self.assertEqual(self.covered(place), ANCHOR)

    def test_full_deletion_is_lost(self):
        at = OLD.index(ANCHOR)
        self.edit([[at, len(ANCHOR), ""]])
        place = self.resolve()
        self.assertEqual((place["how"], place["lines"], place["anchor_status"]), ("lost", None, "deleted"))
        # the same words typed again later are not searched for
        self.edit([[0, 0, ANCHOR]])
        self.assertEqual(self.resolve()["how"], "lost")

    def test_stored_position_never_searches(self):
        self.resolve()
        # the text changes with no journal entry and the base text is not kept: no chain, so lost,
        # and the words are not searched
        os.remove(os.path.join(self.journal.dir, "blobs", anchor.text_id(OLD)))
        self.text = "x\n" + OLD
        place = self.resolve()
        self.assertEqual((place["how"], place["anchor_status"]), ("lost", "no recorded edits"))

    def test_external_write_keeps_place_on_new_text(self):
        # the file is written directly (no journal entry): one word inside the place changes
        self.text = OLD.replace("Papers", "papers")
        place = self.resolve()
        self.assertEqual((place["how"], place["lines"]), ("anchor", [3, 3]))
        self.assertEqual(self.covered(place), "With papers we answer this.")
        self.assertEqual(self.journal.entries("a.tex")[-1]["by"], {"kind": "external"})

    def test_changed_anchor_string_searches_again(self):
        self.text = OLD.replace(ANCHOR, "Other words here.")
        self.resolve()
        data = doc()
        data["items"][0]["where"][0]["anchor"] = "Other words here."
        pl = hitl.Places(self.tmp, "p")
        hitl.resolve(data, lambda n: self.text, pl)
        self.assertEqual(data["items"][0]["where"][0]["how"], "anchor")


if __name__ == "__main__":
    unittest.main()
