import contextlib
import io
import json
import os
import unittest

import helpers
import check
import checks
import collect
import common
import record
import verify

GOOD = "We find that gradient maps change little when the weights of the trained methods are randomized"
EXPL = "The paper states the same finding about randomized weights."


class NormalisationTest(unittest.TestCase):
    def test_ligature_quotes_dashes_whitespace(self):
        paper = "they are ﬁne in “most” cases—but  not\n all."
        self.assertTrue(common.find_literal(paper, 'they are fine in "most" cases-but not all.'))

    def test_line_end_hyphen_removed_or_kept(self):
        paper = "saliency meth-\nods and self-\nsupervised encoders"
        self.assertTrue(common.find_literal(paper, "saliency methods and self"))
        self.assertTrue(common.find_literal(paper, "and self-supervised encoders"))

    def test_no_fuzzy_matching(self):
        paper = "Gradient maps change little."
        self.assertFalse(common.find_literal(paper, "gradient maps change little."))  # case
        self.assertFalse(common.find_literal(paper, "Gradient maps change a little."))
        self.assertFalse(common.find_literal(paper, "Gradient maps change little!"))

    def test_page_and_offset(self):
        paper = "page one\fpage two text\f"
        (start, _), = common.find_literal(paper, "two text")
        self.assertEqual(common.page_of(paper, start), 2)
        self.assertEqual(paper[start:start + 3], "two")


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.p = helpers.Project()
        self.ctx = checks.Context(self.p.paths)
        cites, _ = collect.collect_file(self.p.tex_path, "chapters/sample.tex")
        self.cites = cites
        self.collected = os.path.join(self.p.root, "c.json")
        with open(self.collected, "w") as f:
            json.dump({"citations": cites, "placeholders": [], "unknown_keys": []}, f)

    def tearDown(self):
        self.p.close()

    def cite(self, key, n=0):
        return [c for c in self.cites if c["key"] == key][n]

    def run_verify(self, cands, extra=()):
        path = os.path.join(self.p.root, "r.json")
        out = os.path.join(self.p.root, "v.json")
        with open(path, "w") as f:
            json.dump(cands, f)
        with contextlib.redirect_stdout(io.StringIO()):
            code = verify.main(["--collected", self.collected, "--candidates", path, "--out", out]
                               + list(extra) + self.p.cli())
        with open(out) as f:
            return code, json.load(f)

    def reasons(self, cand):
        code, out = self.run_verify([cand])
        self.assertEqual(code, 1)
        return " | ".join(out["failed"][0]["reasons"])

    def cand(self, key="alpha_2020", n=1, verdict="grounded", quote=GOOD):
        return {"id": self.cite(key, n)["id"], "verdict": verdict, "quote": quote, "explanation": EXPL}

    def test_good_quote_passes_with_page_and_offset(self):
        code, out = self.run_verify([self.cand()])
        self.assertEqual(code, 0, out["failed"])
        self.assertEqual(out["records"][0]["page"], 2)
        with open(self.p.paths.text("alpha_2020")) as f:
            text = f.read()
        self.assertTrue(text[out["located"][0]["offset"]:].startswith("We find that"))

    def test_missing_quote_fails(self):
        r = self.reasons(self.cand(quote="We find that gradient maps change a lot when the weights are randomized"))
        self.assertIn("method A", r)

    def test_method_b_catches_a_tampered_text_file(self):
        fake = "Saliency maps are proven correct in every possible setting we tried here."
        path = self.p.paths.text("alpha_2020")
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:  # on page 2 of the text file only, not in the PDF
            f.write(text.replace("2 Results", fake + "\n2 Results"))
        self.assertIn("method B", self.reasons(self.cand(quote=fake)))

    def test_short_quote_fails(self):
        self.assertIn("fewer than 8 words", self.reasons(self.cand(quote="gradient maps change little")))

    def test_quote_only_in_bibliography_fails(self):
        r = self.reasons(self.cand(quote="Gradients are fine for all models in most settings."))
        self.assertIn("bibliography", r)

    def test_heading_line_fails(self):
        r = self.reasons(self.cand(quote="2 Results on the Behaviour of Gradient Maps Under Noise"))
        self.assertIn("heading", r)

    def test_wrong_paper_fails_and_only_unavailable_passes(self):
        r = self.reasons(self.cand("beta_2019", 0, quote="This document is not the cited work and should never be used"))
        self.assertIn("paper not usable", r)
        code, out = self.run_verify([self.cand("beta_2019", 0, "unavailable", "")])
        self.assertEqual(code, 0, out["failed"])

    def test_unavailable_for_identified_paper_fails(self):
        self.assertIn("judge it", self.reasons(self.cand(verdict="unavailable", quote="")))

    def test_ungrounded_needs_empty_quote(self):
        self.assertIn("quote must be empty", self.reasons(self.cand(verdict="ungrounded")))

    def test_wrong_key_fails(self):
        rec = dict(self.cite("delta_2018"), key="alpha_2020", verdict="grounded", quote=GOOD,
                   explanation=EXPL, page=2, checked="2026-01-01")
        rec["id"] = common.record_id(rec["file"], "alpha_2020", rec["claim"])
        _, _, reasons = checks.check_citation(self.ctx, rec)
        self.assertIn("does not hold key alpha_2020", " | ".join(reasons))

    def test_key_not_in_bib_fails(self):
        rec = dict(self.cite("gamma_2021"), key="nobody_1900", verdict="unavailable", quote="",
                   explanation=EXPL, page=None, checked="2026-01-01")
        _, _, reasons = checks.check_citation(self.ctx, rec)
        self.assertIn("not in the bib", " | ".join(reasons))

    def test_stale_claim_fails(self):
        with open(self.p.tex_path) as f:
            text = f.read().replace("gradient maps change little", "gradient maps never change")
        with open(self.p.tex_path, "w") as f:
            f.write(text)
        self.assertIn("stale", self.reasons(self.cand()))

    def test_schema_extra_or_missing_field_fails(self):
        c = dict(self.cand(), page=2)
        self.assertIn("exactly", self.reasons(c))
        c = self.cand()
        del c["explanation"]
        self.assertIn("exactly", self.reasons(c))
        self.assertIn("verdict", self.reasons(self.cand(verdict="supported")))

    def test_long_explanation_fails(self):
        c = dict(self.cand(), explanation="One. Two. Three. Four.")
        self.assertIn("1 to 3 sentences", self.reasons(c))

    def test_record_then_check_gate(self):
        code, _ = self.run_verify([self.cand()])
        self.assertEqual(code, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(record.main([os.path.join(self.p.root, "v.json")] + self.p.cli()), 0)
            self.assertEqual(check.main(self.p.cli()), 0)
        store = common.load_store(self.p.paths.store)
        self.assertEqual(len(store["citations"]), 1)
        with open(self.p.tex_path) as f:
            text = f.read().replace("change little", "change a lot")
        with open(self.p.tex_path, "w") as f:
            f.write(text)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(self.p.cli()), 1)

    def test_check_gate_catches_edited_quote(self):
        self.run_verify([self.cand()])
        with contextlib.redirect_stdout(io.StringIO()):
            record.main([os.path.join(self.p.root, "v.json")] + self.p.cli())
        store = common.load_store(self.p.paths.store)
        store["citations"][0]["quote"] = GOOD.replace("little", "nothing")
        common.write_json_atomic(self.p.paths.store, store)
        n, failures = check.run(self.p.paths)
        self.assertIn("method A", " | ".join(failures[0]["reasons"]))

    def test_fill_unavailable(self):
        code, out = self.run_verify([], ["--fill-unavailable"])
        keys = sorted(r["key"] for r in out["records"])
        self.assertEqual(keys, ["beta_2019", "delta_2018", "gamma_2021"])


    def test_fill_unavailable_explains_tried_and_reason(self):
        store = common.load_store(self.p.paths.store)
        long_tried = [{"source": "url", "detail": "https://example.org/a. b/" + "x" * 60,
                       "outcome": "HTTP 403. Refused!"}] * 12
        store["papers"]["gamma_2021"] = {"pdf": "cited_papers/gamma_2021.pdf", "source": "", "status": "missing",
                                         "reason": "download-blocked", "tried": long_tried}
        store["papers"]["delta_2018"] = {"pdf": "cited_papers/delta_2018.pdf", "source": "", "status": "missing",
                                         "reason": "paywalled", "tried": [
            {"source": "arxiv", "detail": "eprint, url", "outcome": "no arXiv id in the bib entry"},
            {"source": "doi: openalex", "detail": "10.1/x",
             "outcome": "paywalled: publisher copy only, no open-access location"}]}
        common.write_json_atomic(self.p.paths.store, store)
        code, out = self.run_verify([], ["--fill-unavailable"])
        self.assertEqual(code, 0, out["failed"])
        expl = {r["key"]: r["explanation"] for r in out["records"]}
        self.assertIn("paywalled", expl["delta_2018"])
        self.assertIn("no arXiv id", expl["delta_2018"])
        self.assertIn("cited_papers/delta_2018.pdf", expl["delta_2018"])
        self.assertIn("refused", expl["gamma_2021"])
        self.assertIn("more", expl["gamma_2021"])
        self.assertLessEqual(len(expl["gamma_2021"]), checks.MAX_EXPLANATION)
        self.assertIn("not the cited work", expl["beta_2019"])

    def test_check_gate_needs_reason_and_tried(self):
        store = common.load_store(self.p.paths.store)
        store["papers"]["gamma_2021"] = {"pdf": "cited_papers/gamma_2021.pdf", "source": "", "status": "missing"}
        common.write_json_atomic(self.p.paths.store, store)
        _, failures = check.run(self.p.paths)
        self.assertIn("reason must be one of", " | ".join(failures[0]["reasons"]))


if __name__ == "__main__":
    unittest.main()
