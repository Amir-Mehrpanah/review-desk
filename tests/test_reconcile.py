"""Journal.reconcile: writes the desk did not see are journaled as an exact diff (kind external)."""
import tempfile
import unittest

from reviewdesk import anchor, journal, store


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = store.Store(self.tmp.name, "demo")
        self.log = journal.Journal(self.tmp.name, "demo")

    def tearDown(self):
        self.tmp.cleanup()
        journal._SEEN.clear()

    def comment(self, text, quote):
        self.store.put_blob(text)
        ch = text.index(quote)
        return self.store.add_thread("Ann", anchor.make(text, "f.tex", 1, 1, quote, ch=ch), "hi")

    def span(self, thread, text):
        at, _ = self.store.locate(thread, text)
        if at.get("status") in ("unplaced", "removed"):
            return at["status"]
        self.assertEqual(at["line"], at["end_line"])
        return text.splitlines()[at["line"] - 1][at["ch"]:at["end_ch"]]

    def test_one_word_changed(self):
        old = "alpha beta gamma delta\n"
        after, word = self.comment(old, "delta"), self.comment(old, "beta")
        new = "alpha BETA2 gamma delta\n"
        self.assertEqual(self.span(after, new), "delta")
        self.assertEqual(self.span(word, new), "BETA2")
        entries = self.log.entries("f.tex")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["by"], {"kind": "external"})
        self.assertEqual(journal.apply_ops(old, entries[0]["ops"]), new)

    def test_insertion_before_shifts(self):
        old = "one two three\n"
        t = self.comment(old, "three")
        self.assertEqual(self.span(t, "zero one two three\n"), "three")

    def test_deleted_text_removed(self):
        old = "keep this gone part end\n"
        t = self.comment(old, "gone part")
        self.assertEqual(self.span(t, "keep this end\n"), "removed")

    def test_two_external_writes(self):
        old = "a b c d\n"
        t = self.comment(old, "d")
        mid, new = "x a b c d\n", "x a B c d y\n"
        self.assertEqual(self.span(t, mid), "d")
        self.assertEqual(self.span(t, new), "d")
        entries = self.log.entries("f.tex")
        self.assertEqual([(e["before"], e["after"]) for e in entries],
                         [(anchor.text_id(old), anchor.text_id(mid)), (anchor.text_id(mid), anchor.text_id(new))])
        self.assertIsNotNone(self.log.chain("f.tex", anchor.text_id(old), anchor.text_id(new)))

    def test_old_gap_stays_unplaced_new_writes_work(self):
        old = "p q r\n"
        t = self.comment(old, "r")
        gap = "p q r s\n"          # journaled before blobs were kept: no blob of its after
        self.log.append({"file": "f.tex", "before": "0" * 40, "after": anchor.text_id(gap),
                         "ops": [], "by": {"kind": "editor"}})
        new = "p q r s t\n"
        self.assertEqual(self.span(t, new), "unplaced")
        mark = self.log.entries("f.tex")[-1]
        self.assertEqual((mark["before"], mark["after"], mark["ops"]), (anchor.text_id(new),) * 2 + ([],))
        u = self.comment(new, "t")
        later = "o p q r s t\n"
        self.assertEqual(self.span(u, later), "t")
        self.assertEqual(self.span(t, later), "unplaced")
        self.assertEqual(self.log.entries("f.tex")[-1]["ops"], [[0, 0, "o "]])

    def test_nothing_changed_no_entry(self):
        old = "same text\n"
        t = self.comment(old, "text")
        self.assertEqual(self.span(t, old), "text")
        self.log.reconcile("f.tex", old, base=anchor.text_id(old))
        self.assertEqual(self.log.entries("f.tex"), [])
        new = "same text!\n"
        self.span(t, new)
        self.span(t, new)
        self.assertIsNone(self.log.reconcile("f.tex", new))
        self.assertEqual(len(self.log.entries("f.tex")), 1)

    def test_diff_ops_exact(self):
        for a, b in [("", "x"), ("x", ""), ("abc", "abd"), ("hello world", "help world!"),
                     ("line1\nline2\n" * 300, "line1\nLINE2\n" * 300)]:
            self.assertEqual(journal.apply_ops(a, journal.diff_ops(a, b)), b)


if __name__ == "__main__":
    unittest.main()
