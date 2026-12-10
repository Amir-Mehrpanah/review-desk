import io
import json
import os
import unittest
import urllib.error
from unittest import mock

import helpers
import checks
import fetch


class IdentityTest(unittest.TestCase):
    def setUp(self):
        self.p = helpers.Project()
        self.bib = checks.Context(self.p.paths).bib

    def tearDown(self):
        self.p.close()

    def test_right_paper_passes(self):
        self.assertIsNone(checks.identity(self.p.paths.pdf("alpha_2020"), self.bib["alpha_2020"]))

    def test_wrong_paper_named(self):
        why = checks.identity(self.p.paths.pdf("beta_2019"), self.bib["beta_2019"])
        self.assertIn("title words", why)
        self.assertIn("surname", why)
        self.assertIn("year", why)

    def test_year_tolerance_is_one(self):
        entry = dict(self.bib["alpha_2020"], year="2021")
        self.assertIsNone(checks.identity(self.p.paths.pdf("alpha_2020"), entry))
        entry["year"] = "2022"
        self.assertIn("year", checks.identity(self.p.paths.pdf("alpha_2020"), entry))

    def test_page1_without_a_year_passes_on_title_and_author(self):
        pdf = self.p.paths.pdf("gamma_2025")
        helpers.make_pdf(pdf, [["Alpha Paper on Saliency", "Ann Smith and Bob Jones", "Abstract text here."]])
        self.assertIsNone(checks.identity(pdf, dict(self.bib["alpha_2020"], year="2025")))

    def test_a_book_passes_on_its_title_page_after_a_cover_and_half_title(self):
        pdf = self.p.paths.pdf("gamma_2025")
        title = ["Alpha Paper on Saliency", "Ann Smith and Bob Jones"]
        helpers.make_pdf(pdf, [[], ["Alpha Paper"], title])
        self.assertIsNone(checks.identity(pdf, dict(self.bib["alpha_2020"], year="2025")))
        helpers.make_pdf(pdf, [[]] * 5 + [title])
        self.assertIn("first 5 pages", checks.identity(pdf, dict(self.bib["alpha_2020"], year="2025")))
        helpers.make_pdf(pdf, [[], ["Alpha Paper"], ["Preface"]])
        self.assertIn("no author surname", checks.identity(pdf, dict(self.bib["alpha_2020"], year="2025")))

    def test_placed_wrong_pdf_is_mismatch_and_kept(self):
        key, rec, note = fetch.fetch_one("beta_2019", self.bib["beta_2019"], self.p.paths, {}, False, self.p.root)
        self.assertEqual(rec["status"], "mismatch")
        self.assertIn("by hand", note)

    def test_placed_right_pdf_is_manual(self):
        key, rec, _ = fetch.fetch_one("alpha_2020", self.bib["alpha_2020"], self.p.paths, {}, False, self.p.root)
        self.assertEqual(rec["status"], "manual")

    def test_arxiv_ids_and_landing_pages(self):
        self.assertEqual(list(fetch.arxiv_ids({"url": "https://arxiv.org/abs/1902.10178v2"})), ["1902.10178"])
        self.assertEqual(list(fetch.arxiv_ids({"doi": "10.48550/arXiv.1810.03292"})), ["1810.03292"])
        self.assertEqual(list(fetch.landing_pdfs("https://openreview.net/forum?id=abc-1")),
                         ["https://openreview.net/pdf?id=abc-1"])
        self.assertEqual(list(fetch.landing_pdfs("https://proceedings.mlr.press/v177/sanchez22a.html")),
                         ["https://proceedings.mlr.press/v177/sanchez22a/sanchez22a.pdf"])


def fake_web(pages):
    """http_get stand-in: pages maps a url prefix to bytes, an int (HTTP error) or a dict (JSON)."""
    def get(url, timeout=40, limit=None):
        for prefix, v in pages.items():
            if url.startswith(prefix):
                if isinstance(v, int):
                    raise urllib.error.HTTPError(url, v, "err", {}, io.BytesIO())
                return json.dumps(v).encode() if isinstance(v, dict) else v
        raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO())
    return get


class TriedTest(unittest.TestCase):
    def setUp(self):
        self.p = helpers.Project()
        os.remove(self.p.paths.pdf("alpha_2020"))

    def tearDown(self):
        self.p.close()

    def run_fetch(self, entry, pages):
        with mock.patch.object(fetch, "http_get", fake_web(pages)), mock.patch.object(fetch.time, "sleep"):
            _, rec, note = fetch.fetch_one("alpha_2020", entry, self.p.paths, {}, False, self.p.root)
        return rec

    def test_paywalled_by_doi(self):
        rec = self.run_fetch({"ENTRYTYPE": "article", "title": "Alpha Paper on Saliency", "doi": "10.1/x"},
                             {"https://api.openalex.org/works/doi:": {"open_access": {"is_oa": False}}})
        self.assertEqual((rec["status"], rec["reason"]), ("missing", "paywalled"))
        self.assertEqual(rec["tried"][0]["outcome"], "no arXiv id in the bib entry")
        self.assertIn("paywalled", [t for t in rec["tried"] if t["source"] == "doi: openalex"][0]["outcome"])

    def test_openreview_403_is_blocked(self):
        rec = self.run_fetch({"ENTRYTYPE": "inproceedings", "title": "Alpha Paper on Saliency",
                              "url": "https://openreview.net/forum?id=abc"},
                             {"https://openreview.net/pdf?id=abc": 403})
        self.assertEqual(rec["reason"], "download-blocked")
        t = [t for t in rec["tried"] if t["source"] == "url"][0]
        self.assertEqual((t["detail"], t["outcome"]), ("https://openreview.net/pdf?id=abc", "HTTP 403"))

    def test_html_page_and_book(self):
        entry = {"ENTRYTYPE": "article", "title": "Alpha Paper on Saliency", "url": "https://x.org/page"}
        pages = {"https://x.org/page": b"<!DOCTYPE html><html>hi</html>"}
        rec = self.run_fetch(entry, pages)
        self.assertEqual(rec["reason"], "not-a-pdf")
        self.assertIn("HTML page, not a PDF", [t["outcome"] for t in rec["tried"]])
        self.assertEqual(self.run_fetch(dict(entry, ENTRYTYPE="book"), pages)["reason"], "book")

    def test_wrong_version_is_identity_mismatch(self):
        with open(self.p.paths.pdf("beta_2019"), "rb") as f:
            wrong = f.read() + b" " * 12000
        rec = self.run_fetch({"ENTRYTYPE": "article", "title": "Alpha Paper on Saliency", "author": "Smith, Ann",
                              "year": "2020", "eprint": "2001.00001"}, {"https://arxiv.org/pdf/2001.00001": wrong})
        self.assertEqual(rec["reason"], "identity-mismatch")
        self.assertIn("not the cited work", rec["tried"][0]["outcome"])

    def test_no_identifier_and_found(self):
        rec = self.run_fetch({"ENTRYTYPE": "article", "title": "Alpha Paper on Saliency"}, {})
        self.assertEqual(rec["reason"], "no-identifier")
        helpers.make_pdf(os.path.join(self.p.root, "a.pdf"), helpers.ALPHA * 30)
        with open(os.path.join(self.p.root, "a.pdf"), "rb") as f:
            good = f.read()
        entry = {"ENTRYTYPE": "article", "title": "Alpha Paper on Saliency", "author": "Smith, Ann",
                 "year": "2020", "eprint": "2001.00001"}
        rec = self.run_fetch(entry, {"https://arxiv.org/pdf/2001.00001": good})
        self.assertEqual(rec["status"], "downloaded")
        self.assertEqual(rec["tried"][-1]["outcome"], "downloaded")


if __name__ == "__main__":
    unittest.main()
