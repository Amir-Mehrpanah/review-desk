import os
import shutil
import tempfile
import unittest

from reviewdesk import bib

BBL = r"""
\refsection{0}
  \entry{rudin_stop_2019}{article}{}{}
    \name{author}{2}{}{%
      {{hash=1}{%
         family={Rudin},
         familyi={R\bibinitperiod},
         given={Cynthia},
         giveni={C\bibinitperiod}}}%
      {{hash=2}{%
         family={Njieutcheu\bibnamedelima Tassi},
         given={C{\'e}drique},
         giveni={C\bibinitperiod}}}%
    }
    \field{journaltitle}{Nature Machine Intelligence}
    \field{title}{Stop explaining {black box} models}
    \field{year}{2019}
    \field{pages}{206\bibrangedash 215}
    \verb{doi}
    \verb 10.1038/s42256-019-0048-x
    \endverb
  \endentry
\endrefsection
"""


class Bib(unittest.TestCase):
    def test_biblatex_entry(self):
        e = bib.parse(BBL)["rudin_stop_2019"]
        self.assertEqual(e["title"], "Stop explaining black box models")
        self.assertEqual(e["authors"], ["Cynthia Rudin", "Cedrique Njieutcheu Tassi"])
        self.assertEqual((e["venue"], e["year"], e["doi"]), ("Nature Machine Intelligence", "2019", "10.1038/s42256-019-0048-x"))

    def test_thebibliography_when_there_is_no_bbl(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        main = os.path.join(d, "main.tex")
        with open(main, "w") as h:
            h.write("\\begin{thebibliography}{1}\n\\bibitem{knuth84} D.~E. Knuth. \\emph{Literate} programming.\n"
                    "\\bibitem[H69]{hoare69} C. Hoare.\n\\end{thebibliography}\n")
        out = bib.read(os.path.join(d, "main.bbl"), main)
        self.assertEqual(out, {"knuth84": {"text": "D. E. Knuth. Literate programming."}, "hoare69": {"text": "C. Hoare."}})


if __name__ == "__main__":
    unittest.main()
