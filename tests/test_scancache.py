import os
import tempfile
import unittest

from reviewdesk import anchor, commentmarks, linemarks, scancache
from tests import helpers


class Cache(unittest.TestCase):
    def test_a_saved_scan_is_read_back_and_a_new_text_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scans.pickle")
            calls = []

            def scan(text):
                calls.append(text)
                return len(text)
            first = scancache.ScanCache(path)
            self.assertEqual(first.get("k", "abc", lambda: scan("abc"), True), 3)
            self.assertEqual(first.get("k", "abc", lambda: scan("abc"), True), 3)
            first.save()
            second = scancache.ScanCache(path)
            self.assertEqual(second.get("k", "abc", lambda: scan("abc"), True), 3)
            self.assertEqual(second.get("k", "abc", lambda: scan("abc"), False), 3)   # another key part
            self.assertEqual(second.get("k", "abcd", lambda: scan("abcd"), True), 4)
            self.assertEqual(calls, ["abc", "abc", "abcd"])

    def test_another_code_version_or_a_broken_file_is_an_empty_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scans.pickle")
            cache = scancache.ScanCache(path)
            cache.get("k", "abc", lambda: 1)
            cache.save()
            other = scancache.ScanCache(path)
            other.version = "another"
            other.old = {}
            other.get("k", "abc", lambda: 2)
            other.save()
            self.assertEqual(scancache.ScanCache(path).get("k", "abc", lambda: 3), 3)
            with open(path, "wb") as handle:
                handle.write(b"not a pickle")
            self.assertEqual(scancache.ScanCache(path).get("k", "abc", lambda: 4), 4)

    def test_without_a_path_every_scan_runs(self):
        cache = scancache.ScanCache()
        self.assertEqual([cache.get("k", "a", lambda: n) for n in (1, 2)], [1, 2])
        cache.save()   # nothing to write


class Instrument(unittest.TestCase):
    TEXT = ("\\documentclass{article}\n\\begin{document}\n\\input{chap}\nOne two.\n\\label{x}\n"
            "Three four \\emph{five} six\n\\end{document}\n")
    CHAP = "A chapter with words.\n\n\\begin{itemize}\n\\item First item here\n\\end{itemize}\nLast words\n"

    def build(self, tmp, cache):
        disk, copy = os.path.join(tmp, "disk"), os.path.join(tmp, "copy")
        for d in (disk, copy):
            helpers.write(os.path.join(d, "main.tex"), self.TEXT)
            helpers.write(os.path.join(d, "chap.tex"), self.CHAP)
        base = anchor.text_id(self.TEXT)
        start = self.TEXT.index("Three")
        thread = {"id": "c-0", "status": "open", "anchor": {"type": "source", "file": "main.tex", "line": 6,
                                                           "base": base, "start": start, "end": start + 10}}
        names = ["chap.tex", "main.tex"]
        pins = commentmarks.instrument(copy, disk, "main.tex", [thread], {base: self.TEXT}.get, files=names, cache=cache)
        lines = linemarks.instrument(copy, disk, "main.tex", names, pins, cache=cache)
        cache.save()
        marked = {}
        for name in names:
            with open(os.path.join(copy, name)) as handle:
                marked[name] = handle.read()
        return pins, lines, marked

    def test_marks_from_the_cache_are_the_marks_of_a_fresh_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            fresh = self.build(os.path.join(tmp, "a"), scancache.NONE)
            path = os.path.join(tmp, "scans.pickle")
            first = self.build(os.path.join(tmp, "b"), scancache.ScanCache(path))
            cached = scancache.ScanCache(path)
            self.assertTrue(cached.old)
            again = self.build(os.path.join(tmp, "c"), cached)
            self.assertTrue(cached.new and set(cached.new) <= set(cached.old))   # every scan from the cache
            self.assertEqual(fresh, first)
            self.assertEqual(fresh, again)
            self.assertTrue(fresh[1]["ids"] and fresh[0]["words"]["words"] and fresh[0]["ids"])


if __name__ == "__main__":
    unittest.main()
