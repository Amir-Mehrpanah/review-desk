import unittest

import helpers  # noqa: F401  (puts scripts/ on the path)
import checks

PROSE = ("The discrete Fourier transform maps a finite sequence to its spectrum, and the\n"
         "properties we derived for the DTFT carry over with sums in place of integrals.\n"
         "Thus, as with the DTFT and DFT in Chapter 3, convolution in the time domain\n"
         "corresponds to multiplication in the Fourier domain, which we use below.\n") * 6
REFS = "".join("[{0}] A. Author{0} and B. Writer. A title of paper {0}. IEEE Trans. Signal Process.,\n"
               "{0}(2):1-10, March 199{1}.\n".format(i, i % 10) for i in range(1, 31))
CHAPTER_REFS = "".join("[{0}] C. Name. Another work {0}. Proc. IEEE, 2001.\n".format(i) for i in range(1, 6))
TOC = "Contents\n1 Introduction\n1\n2 Fourier series\n45\nReferences\n675\nIndex\n681\n\f"
BODY_QUOTE = "convolution in the time domain\ncorresponds to multiplication in the Fourier domain"
REF_QUOTE = "A title of paper 17. IEEE Trans. Signal Process."


def bib_hits(paper, quote):
    """Whether each occurrence of quote lies in a bibliography region."""
    regions = checks.bib_regions(paper)
    return [any(a <= i < b for a, b in regions) for i in range(len(paper)) if paper.startswith(quote, i)]


def in_bib(paper, quote):
    """True when every occurrence is in the bibliography, False when none is."""
    hits = bib_hits(paper, quote)
    assert hits and len(set(hits)) == 1, hits
    return hits[0]


class BibRegionsTest(unittest.TestCase):
    def test_toc_references_line_starts_no_region(self):
        paper = TOC + "Chapter 1\nIntroduction\n" + PROSE + "\f" + PROSE
        self.assertFalse(in_bib(paper, BODY_QUOTE))
        self.assertEqual(checks.bib_regions(paper), [])

    def test_final_reference_list_is_bibliography(self):
        paper = TOC + PROSE + "\fReferences\n" + REFS + "\fIndex\nalias, 12\nbasis, 40-45\n" * 5
        self.assertTrue(in_bib(paper, REF_QUOTE))
        self.assertFalse(in_bib(paper, BODY_QUOTE))

    def test_index_after_reference_list_is_not_bibliography(self):
        paper = "References\n" + REFS + "\f" + "aliasing, 12\nbasis\northonormal, 40\n" * 10 + PROSE
        self.assertFalse(in_bib(paper, BODY_QUOTE))

    def test_mid_book_chapter_references_end_at_next_chapter(self):
        chapter = "Chapter {}\nSignals\n" + PROSE + "References\n" + CHAPTER_REFS + "\f"
        paper = "".join(chapter.format(i) for i in range(1, 4))
        self.assertFalse(in_bib(paper, BODY_QUOTE))
        self.assertTrue(in_bib(paper, "Another work 3. Proc. IEEE, 2001."))

    def test_two_column_page_reference_list_after_other_column(self):
        paper = PROSE.replace(BODY_QUOTE, "x") + "References\n" + PROSE + REFS
        self.assertTrue(in_bib(paper, REF_QUOTE))
        self.assertFalse(in_bib(paper, BODY_QUOTE))

    def test_running_head_references_over_body_text(self):
        paper = "References\n" + REFS + "\f" + "References\n" + PROSE * 3
        self.assertFalse(in_bib(paper, BODY_QUOTE))


if __name__ == "__main__":
    unittest.main()
