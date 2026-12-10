"""Test helpers: a temporary project with a tiny hand-built PDF (no external tools but pdftotext)."""
import argparse
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import common  # noqa: E402
import fetch  # noqa: E402

ALPHA = [
    ["Alpha Paper on Saliency", "Ann Smith and Bob Jones", "Conference on Things 2020",
     "Abstract", "We study saliency maps for image classifiers and report that they are popular.",
     "This paragraph pads the first page with enough words for the text check to see a real",
     "page of prose, since a page with almost nothing on it is treated as a scanned image."],
    ["2 Results on the Behaviour of Gradient Maps Under Noise",
     "We find that gradient maps change little when the weights of the trained meth-",
     "ods are randomized, which is a warning for practitioners who rely on self-",
     "supervised encoders and on gradient methods in general for their analyses."],
    ["References",
     "[1] C. Doe et al., Gradients are fine for all models in most settings. In Proceedings",
     "of the Workshop on Fine Things, 2019."],
]
BETA_WRONG = [["Something Else Entirely", "Pat Other", "Journal 2005",
               "This document is not the cited work and should never be used for grounding."]]


def make_pdf(path, pages):
    """Write a minimal PDF (Helvetica, one text line per entry) with the given pages."""
    objs = {1: "<< /Type /Catalog /Pages 2 0 R >>",
            3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids, n = [], 4
    for lines in pages:
        esc = [l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for l in lines]
        stream = "BT /F1 10 Tf 12 TL 50 750 Td " + " ".join("({}) Tj T*".format(l) for l in esc) + " ET"
        objs[n] = "<< /Length {} >>\nstream\n{}\nendstream".format(len(stream), stream)
        objs[n + 1] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       "/Resources << /Font << /F1 3 0 R >> >> /Contents {} 0 R >>".format(n))
        kids.append("{} 0 R".format(n + 1))
        n += 2
    objs[2] = "<< /Type /Pages /Kids [{}] /Count {} >>".format(" ".join(kids), len(kids))
    out, offsets = "%PDF-1.4\n", {}
    for i in sorted(objs):
        offsets[i] = len(out.encode("latin-1"))
        out += "{} 0 obj\n{}\nendobj\n".format(i, objs[i])
    xref = len(out.encode("latin-1"))
    out += "xref\n0 {}\n0000000000 65535 f \n".format(len(objs) + 1)
    out += "".join("{:010d} 00000 n \n".format(offsets[i]) for i in sorted(objs))
    out += "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{}\n%%EOF\n".format(len(objs) + 1, xref)
    with open(path, "wb") as f:
        f.write(out.encode("latin-1"))


class Project:
    """root/tex/{chapters/sample.tex, refs.bib}, root/cited_papers/{alpha,beta}.pdf and text."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="cg-test-")
        os.makedirs(os.path.join(self.root, "tex", "chapters"))
        shutil.copy(os.path.join(HERE, "fixtures", "sample.tex"), self.tex_path)
        shutil.copy(os.path.join(HERE, "fixtures", "refs.bib"), os.path.join(self.root, "tex", "refs.bib"))
        self.args = argparse.Namespace(root=self.root, latex="tex", bib="refs.bib")
        self.paths = common.Paths(self.args)
        os.makedirs(self.paths.text_dir)
        for key, pages in (("alpha_2020", ALPHA), ("beta_2019", BETA_WRONG)):
            make_pdf(self.paths.pdf(key), pages)
            fetch.extract_text(self.paths.pdf(key), self.paths.text(key))

    @property
    def tex_path(self):
        return os.path.join(self.root, "tex", "chapters", "sample.tex")

    def cli(self):
        return ["--root", self.root, "--latex", "tex", "--bib", "refs.bib"]

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)
