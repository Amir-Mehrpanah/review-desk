import contextlib
import io
import json
import os
import shutil
import unittest

import helpers
import check
import collect
import common
import fetch
import record
import verify
import accept

GOOD = "We find that gradient maps change little when the weights of the trained methods are randomized"
EXPL = "The paper states the same finding about randomized weights."
EPSILON = "@article{epsilon_2020, title = {Alpha Paper on Saliency}, author = {Smith, Ann}, year = {2020}}\n"


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.p = helpers.Project()

    def tearDown(self):
        self.p.close()

    def quiet(self, fn, argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = fn(argv + self.p.cli())
        return code, out.getvalue()

    def ground_and_record(self, verdict="grounded"):
        """Collect, verify the grounded alpha_2020 \\citet and record it -> its id."""
        cites, _ = collect.collect_file(self.p.tex_path, "chapters/sample.tex")
        cite = [c for c in cites if c["key"] == "alpha_2020"][1]
        c_path, r_path, v_path = (os.path.join(self.p.root, n) for n in ("c.json", "r.json", "v.json"))
        with open(c_path, "w") as f:
            json.dump({"citations": cites}, f)
        with open(r_path, "w") as f:
            json.dump([{"id": cite["id"], "verdict": verdict, "quote": GOOD, "explanation": EXPL}], f)
        self.assertEqual(self.quiet(verify.main, ["--collected", c_path, "--candidates", r_path,
                                                  "--out", v_path])[0], 0)
        self.assertEqual(self.quiet(record.main, [v_path])[0], 0)
        return cite["id"]

    def records(self):
        return common.load_store(self.p.paths.store)["citations"]

    def test_user_acceptance_is_kept_by_a_recheck_and_can_be_undone(self):
        rid = self.ground_and_record("partial")
        self.assertEqual(self.quiet(accept.main, [rid, "--by", "amir", "--note", "good enough"])[0], 0)
        rec = self.records()[0]
        self.assertEqual((rec["verdict"], rec["assessed"], rec["accepted"]["by"]), ("grounded", "partial", "amir"))
        self.assertEqual(check.run(self.p.paths)[1], [])
        self.ground_and_record("partial")                      # a later run of the same claim
        rec = self.records()[0]
        self.assertEqual((rec["verdict"], rec["assessed"]), ("grounded", "partial"))
        self.assertEqual(self.quiet(accept.main, [rid, "--undo"])[0], 0)
        rec = self.records()[0]
        self.assertEqual(rec["verdict"], "partial")
        self.assertNotIn("accepted", rec)
        self.assertEqual(check.run(self.p.paths)[1], [])

    def test_acceptance_needs_both_fields(self):
        import checks
        rec = dict(self.records()[0]) if self.records() else None
        rid = self.ground_and_record("partial")
        rec = dict(self.records()[0], accepted={"by": "amir", "date": "2026-11-29"})
        self.assertTrue(any("together" in r for r in checks.check_record_schema(rec)))

    def test_regrounded_sentence_drops_its_stale_record(self):
        old = self.ground_and_record()
        with open(self.p.tex_path) as f:
            text = f.read().replace("when the weights are", "when all weights are")
        with open(self.p.tex_path, "w") as f:
            f.write(text)
        self.assertEqual([r["id"] for r in self.records()], [old])  # stale, cite still there: kept
        new = self.ground_and_record()
        self.assertNotEqual(old, new)
        self.assertEqual([r["id"] for r in self.records()], [new])
        self.assertEqual(check.run(self.p.paths)[1], [])

    def edit(self, old, new):
        with open(self.p.tex_path) as f:
            text = f.read()
        with open(self.p.tex_path, "w") as f:
            f.write(text.replace(old, new))

    def test_editing_the_key_list_keeps_the_record(self):
        rid = self.ground_and_record()
        self.edit("\\citet{alpha_2020}", "\\citet{alpha_2020, beta_2019}")
        self.assertEqual(check.run(self.p.paths)[1], [])
        cites, _ = collect.collect_file(self.p.tex_path, "chapters/sample.tex")
        self.assertIn(rid, [c["id"] for c in cites])
        self.assertEqual(self.ground_and_record(), rid)       # a re-check replaces, same id
        self.edit("\\citet{alpha_2020, beta_2019}", "\\citet{alpha_2020}")
        self.assertEqual([r["id"] for r in self.records()], [rid])
        self.assertEqual(check.run(self.p.paths)[1], [])
        self.edit("\\citet[p.~2]{alpha_2020}", "")         # options are compared as before
        self.edit("\\citet{alpha_2020}", "\\citet[p.~2]{alpha_2020}")
        self.assertTrue(check.run(self.p.paths)[1])

    def test_legacy_ids_are_upgraded_on_load_and_by_the_migration(self):
        import migrate_keylists
        rid = self.ground_and_record()
        with open(self.p.paths.store) as f:
            raw = json.load(f)
        rec = raw["citations"][0]
        rec["id"], rec["claim_sha256"] = common.legacy_ids(rec)
        rec["anchor"] = "\\citet{alpha_2020}"             # unique only while key lists counted
        with open(self.p.tex_path, "a") as f:
            f.write("See also \\citet{beta_2019}.\n")
        with open(self.p.paths.store, "w") as f:
            json.dump(raw, f)
        self.assertEqual(self.records()[0]["id"], rid)          # load_store upgrades in memory
        code, out = self.quiet(migrate_keylists.main, ["--dry-run"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual((report["changed"], report["anchors_no_longer_unique"][0]["id"]), (1, rid))
        with open(self.p.paths.store) as f:
            self.assertNotEqual(json.load(f)["citations"][0]["id"], rid)  # dry run wrote nothing
        self.assertEqual(self.quiet(migrate_keylists.main, [])[0], 0)
        with open(self.p.paths.store) as f:
            stored = json.load(f)["citations"][0]
        self.assertEqual(stored["id"], rid)
        self.assertEqual(stored["anchor"], "As shown by \\citet{alpha_2020}")
        self.assertEqual(check.run(self.p.paths)[1], [])

    def candidate_bib(self):
        path = os.path.join(self.p.root, "candidate.bib")
        with open(path, "w") as f:
            f.write(EPSILON)
        shutil.copy(self.p.paths.pdf("alpha_2020"), self.p.paths.pdf("epsilon_2020"))
        return path

    def test_candidate_is_checked_against_its_candidate_bib(self):
        path = self.candidate_bib()
        self.quiet(fetch.main, ["epsilon_2020", "--candidate-bib", path])
        paper = common.load_store(self.p.paths.store)["papers"]["epsilon_2020"]
        self.assertEqual((paper["status"], paper["candidate"], paper["candidate_bib"]), ("manual", True, path))
        failures = check.run(self.p.paths)[1]
        self.assertFalse([f for f in failures if f.get("paper") == "epsilon_2020"], failures)
        os.remove(path)
        failures = check.run(self.p.paths)[1]
        self.assertIn("candidate bib", " ".join(failures[0]["reasons"]))

    def test_record_prunes_uncited_papers_outside_the_bib_and_promotes_candidates(self):
        path = self.candidate_bib()
        self.quiet(fetch.main, ["epsilon_2020", "--candidate-bib", path])
        store = common.load_store(self.p.paths.store)
        store["papers"]["zeta_2001"] = {"pdf": "cited_papers/zeta_2001.pdf", "source": "", "status": "missing",
                                        "reason": "no-identifier", "tried": [
                                            {"source": "bib", "detail": "zeta_2001", "outcome": "key not in the bib"}]}
        common.write_json_atomic(self.p.paths.store, store)
        self.ground_and_record()
        papers = common.load_store(self.p.paths.store)["papers"]
        self.assertNotIn("zeta_2001", papers)
        self.assertTrue(papers["epsilon_2020"]["candidate"])
        with open(os.path.join(self.p.root, "tex", "refs.bib"), "a") as f:
            f.write(EPSILON)
        self.ground_and_record()
        papers = common.load_store(self.p.paths.store)["papers"]
        self.assertNotIn("candidate", papers["epsilon_2020"])
        self.assertEqual(check.run(self.p.paths)[1], [])


if __name__ == "__main__":
    unittest.main()
