import unittest

import helpers
import collect


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.p = helpers.Project()
        self.cites, self.ph = collect.collect_file(self.p.tex_path, "chapters/sample.tex")

    def tearDown(self):
        self.p.close()

    def keys(self):
        return [c["key"] for c in self.cites]

    def test_multi_key_with_optional_arg(self):
        beta, gamma = [c for c in self.cites if c["key"] in ("beta_2019", "gamma_2021")]
        self.assertEqual(beta["anchor"], gamma["anchor"])
        self.assertIn("\\citep[Sec.~3]{beta_2019, gamma_2021}", beta["anchor"])
        self.assertEqual(beta["claim"], gamma["claim"])
        self.assertNotEqual(beta["id"], gamma["id"])

    def test_abbreviation_does_not_end_sentence(self):
        beta = next(c for c in self.cites if c["key"] == "beta_2019")
        self.assertTrue(beta["claim"].startswith("They can fail, e.g. under randomization"))
        self.assertTrue(beta["claim"].endswith("gamma_2021}."))
        self.assertEqual(beta["line"], 3)

    def test_comments_skipped_escaped_percent_kept(self):
        self.assertNotIn("commented_2000", self.keys())
        self.assertNotIn("hidden_2001", self.keys())
        delta = next(c for c in self.cites if c["key"] == "delta_2018")
        self.assertEqual(delta["claim"], "Prices rose by 5\\% \\cite{delta_2018}.")

    def test_todo_keys_are_placeholders(self):
        self.assertEqual([p["key"] for p in self.ph], ["todo-uncertainty", "TODO-cite-audio"])
        self.assertFalse(any(k.lower().startswith("todo") for k in self.keys()))

    def test_citet_and_unique_anchors(self):
        self.assertEqual(self.keys().count("alpha_2020"), 2)
        with open(self.p.tex_path) as f:
            text = f.read()
        for c in self.cites:
            self.assertEqual(text.count(c["anchor"]), 1, c["anchor"])

    def test_claim_and_hash(self):
        first = self.cites[0]
        self.assertEqual(first["claim"], "Saliency maps are popular for image classifiers \\cite{alpha_2020}.")
        import common
        self.assertEqual(first["claim_sha256"], common.claim_hash(first["claim"]))
        self.assertEqual(first["claim_sha256"], common.sha256(
            "Saliency maps are popular for image classifiers \\cite{}."))
        self.assertEqual(first["id"], common.record_id("chapters/sample.tex", "alpha_2020", first["claim"]))

    def test_key_list_does_not_count(self):
        import common
        self.assertEqual(common.cite_free("x \\citep[Sec.~3]{a, b} y \\cite{c}."), "x \\citep[Sec.~3]{} y \\cite{}.")
        beta = next(c for c in self.cites if c["key"] == "beta_2019")
        with open(self.p.tex_path) as f:
            text = f.read()
        with open(self.p.tex_path, "w") as f:
            f.write(text.replace("{beta_2019, gamma_2021}", "{beta_2019}"))
        cites, _ = collect.collect_file(self.p.tex_path, "chapters/sample.tex")
        again = next(c for c in cites if c["key"] == "beta_2019")
        self.assertEqual((again["id"], again["claim_sha256"]), (beta["id"], beta["claim_sha256"]))
        self.assertNotEqual(again["claim"], beta["claim"])  # stored text keeps the key list
        self.assertNotIn("gamma_2021", [c["key"] for c in cites])
        # an anchor is unique with key lists ignored: \cite{x} alone would match every \cite
        self.assertEqual(len(common.anchor_spans(text, "\\cite{alpha_2020}")), 6)
        for c in self.cites:
            self.assertEqual(len(common.anchor_spans(text, c["anchor"])), 1, c["anchor"])

    def test_line_range(self):
        cites, _ = collect.collect_file(self.p.tex_path, "chapters/sample.tex", 6, 8)
        self.assertEqual([c["key"] for c in cites], ["delta_2018", "alpha_2020"])


if __name__ == "__main__":
    unittest.main()
