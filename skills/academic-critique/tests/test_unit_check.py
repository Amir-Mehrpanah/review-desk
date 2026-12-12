"""Tests of unit_check.py's "paper as subject" check. Run from the skill directory:
python3 -m unittest discover -s tests"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "critic" / "voice" / "data"
sys.path.insert(0, str(DATA))
from unit_check import paper_subjects  # noqa: E402


def verbs(tex):
    return [v for v, _ in paper_subjects(tex)]


class PaperSubject(unittest.TestCase):
    def test_hits(self):
        cases = {
            r"Paper~\ref{paper:x} proves a bound on the error of the estimator.": ["proves"],
            r"Papers~\ref{paper:x} and \ref{paper:y} compare both estimators on images.": ["compare"],
            r"Papers~\ref{paper:x}, \ref{paper:y} and~\ref{paper:z} use one kernel.": ["use"],
            r"Paper~\ref{paper:x} therefore holds that the kernel is optimal.": ["holds"],
            r"Under weak assumptions, Paper~\ref{paper:x} derives the rate of the estimator.": ["derives"],
            r"Hence, \cref{paper:x} gives the rate of the estimator.": ["gives"],
            r"The estimator is cheap, and Paper~\ref{paper:y} also extends it to graphs.": ["extends"],
            r"The kernel that Paper~\ref{paper:x} chooses is smooth enough.": ["chooses"],
            r"Paper~\ref{paper:x}, in turn, bounds the variance of the estimator.": ["bounds"],
            r"Paper~\ref{paper:x} is a study of the estimator on images.": ["is"],
        }
        for tex, want in cases.items():
            with self.subTest(tex=tex):
                self.assertEqual(verbs(tex), want)

    def test_two_in_one_sentence(self):
        tex = r"Paper~\ref{paper:x} fits the model, and Paper~\ref{paper:y} tests it on graphs."
        self.assertEqual(verbs(tex), ["fits", "tests"])

    def test_non_hits(self):
        for tex in [
            r"In Paper~\ref{paper:x}, we prove a bound on the error of the estimator.",
            r"In Paper~\ref{paper:x} we prove a bound on the error of the estimator.",
            r"In Papers~\ref{paper:x} and \ref{paper:y} we compare both estimators.",
            r"With Paper~\ref{paper:x}, we extend the estimator to graphs.",
            r"The bound of Paper~\ref{paper:x} is tight for smooth kernels.",
            r"The estimator is tight for smooth kernels (Paper~\ref{paper:x}).",
            r"The estimator is tight (\cref{sec:a}, Papers~\ref{paper:x} and \ref{paper:y}).",
            r"A smooth kernel in Paper~\ref{paper:x} also lowers the variance.",
            r"The kernel of \cref{paper:x} gives a smooth estimate of the density.",
            r"Section~\ref{sec:a} gives the rate of the estimator on graphs.",
            r"% Paper~\ref{paper:x} proves a bound, in a comment only." + "\nWe test the bound on images.",
        ]:
            with self.subTest(tex=tex):
                self.assertEqual(verbs(tex), [])

    def test_genre_gates_the_flag(self):
        tex = r"Paper~\ref{paper:x} proves a bound on the error of the estimator in all our cases."

        def items(*genre):
            r = subprocess.run([sys.executable, "-I", str(DATA / "unit_check.py"), "-", "--json", *genre],
                               input=tex, capture_output=True, text=True, check=True)
            return [i for i in json.loads(r.stdout)["items"] if i["metric"] == "paper as subject"]

        for g in ("kappa", "thesis"):
            got = items("--genre", g)
            self.assertEqual(len(got), 1)
            self.assertTrue(got[0]["flag"].startswith("FLAG"))
        self.assertEqual(items(), [])


if __name__ == "__main__":
    unittest.main()
