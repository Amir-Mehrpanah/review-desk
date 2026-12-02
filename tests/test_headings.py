"""Placing plan nodes that name no label: title keys, headings in document
order, ancestor scoping, ambiguity and inheritance."""
import unittest

from reviewdesk import headings, plantree

MAIN = r"""\documentclass{book}
\def\appendix{\relax}        % a definition, not a switch
\renewcommand{\section}{\oldsection}
\begin{document}
\frontmatter
\chapter*{Acknowledgment}
\mainmatter
\input{ch/intro}
\include{ch/method}
% \section{Commented Out}
\end{document}
"""
INTRO = r"""\chapter{Introduction}\label{ch:intro}
\section{Motivation}
Some text.
\subsection[Short]{A Lesson from History: When Intuition Fails}
\section{Scope of the Thesis}
\paragraph{Results.} The scope has results too.
"""
METHOD = r"""\chapter{Method}
\section{Motivation}
\section{Results}
\section*{Results}
"""
FILES = {"main.tex": MAIN, "ch/intro.tex": INTRO, "ch/method.tex": METHOD, "unused.tex": "\\section{Spare}\n"}


def node(node_id, title, parent=None, source=None, place=None):
    return {"id": node_id, "title": title, "parent": parent, "children": [], "source": source, "place": place,
            "status": "", "note": "", "order": "", "body": "", "file": node_id + ".md"}


def tree_of(*nodes):
    by_id = {n["id"]: n for n in nodes}
    roots = []
    for n in nodes:
        if n["parent"]:
            by_id[n["parent"]]["children"].append(n["id"])
        else:
            roots.append(n["id"])
    return {"roots": roots, "nodes": by_id}


def resolve(tree):
    return plantree.resolve_sources(tree, FILES.get, files=sorted(FILES), main="main.tex")["nodes"]


class TitleTest(unittest.TestCase):
    def test_numbers_are_stripped(self):
        for title, rest in (("1.1 Motivation", "Motivation"), ("Ch. 1 -- Introduction", "Introduction"),
                            ("Chapter 3: Results", "Results"), ("Sec. 2.1 Details", "Details"),
                            ("Part I -- the kappa", "the kappa"), ("A.2 Proofs", "Proofs"),
                            ("3.2 p4 -- ante-hoc design", "ante-hoc design"), ("80% seminar", "80% seminar"),
                            ("Dedication", "Dedication")):
            self.assertEqual(headings.split_title(title), rest, title)

    def test_keys_try_the_part_before_the_dash(self):
        self.assertEqual(headings.title_keys("2.3 Evaluating attributions -- faithfulness, complexity, robustness"),
                         ["evaluating attributions faithfulness complexity robustness",
                          "evaluating attributions"])

    def test_normalise_drops_case_markup_and_punctuation(self):
        self.assertEqual(headings.normalise(r"\textit{Toward} a  Principled Theory of XAI"),
                         "toward a principled theory of xai")
        self.assertEqual(headings.normalise(r"Global Interpretability vs.\ Local Explainability"),
                         "global interpretability vs local explainability")
        self.assertEqual(headings.normalise(r"Curvature, Sharpness \& SGD\label{sec:x}"), "curvature sharpness and sgd")
        self.assertEqual(headings.normalise("What Is It -- and Why?"), "what is it and why")


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.index = headings.Index(sorted(FILES), FILES.get, "main.tex")

    def test_document_order_follows_inputs_and_skips_comments_and_definitions(self):
        reached = [(h["file"], h["line"], h["title"]) for h in self.index.headings if h["reached"]]
        self.assertEqual(reached, [
            ("main.tex", 6, "Acknowledgment"), ("ch/intro.tex", 1, "Introduction"), ("ch/intro.tex", 2, "Motivation"),
            ("ch/intro.tex", 4, "A Lesson from History: When Intuition Fails"), ("ch/intro.tex", 5, "Scope of the Thesis"),
            ("ch/intro.tex", 6, "Results."), ("ch/method.tex", 1, "Method"), ("ch/method.tex", 2, "Motivation"),
            ("ch/method.tex", 3, "Results"), ("ch/method.tex", 4, "Results")])
        spare = [h for h in self.index.headings if h["title"] == "Spare"][0]
        self.assertFalse(spare["reached"])
        self.assertEqual(self.index.closure("main.tex"), ["main.tex", "ch/intro.tex", "ch/method.tex"])


class PlaceTest(unittest.TestCase):
    def place(self, nodes, n):
        src = nodes[n]["source"]
        return (src["how"], src["file"], src.get("line"))

    def test_heading_scoped_by_the_parent_exact_titles_only(self):
        nodes = resolve(tree_of(
            node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("c1-mot", "1.1 Motivation", "c1"),
            node("c1-hist", "1.1.1 A lesson from history -- the parallel postulate", "c1-mot"),
            node("c1-scope", "1.2 The scope of the thesis", "c1"),
            node("c1-scope-res", "1.2.1 Results", "c1-scope"),
            node("c2", "Ch. 2 Method"),
            node("c2-mot", "2.1 Motivation", "c2")))
        self.assertEqual(self.place(nodes, "c1"), ("label", "ch/intro.tex", 1))
        self.assertEqual(self.place(nodes, "c1-mot"), ("heading", "ch/intro.tex", 2))
        # the part before " -- " and a near title are no match (no partial or fuzzy place)
        self.assertEqual(self.place(nodes, "c1-hist"), ("inherited", "ch/intro.tex", 2))
        self.assertEqual(self.place(nodes, "c1-scope"), ("inherited", "ch/intro.tex", 1))
        # "Results" is a section of chapter 2 too; in chapter 1, the section its parent shows, it is the paragraph
        self.assertEqual(self.place(nodes, "c1-scope-res"), ("heading", "ch/intro.tex", 6))
        self.assertEqual(self.place(nodes, "c2"), ("heading", "ch/method.tex", 1))
        self.assertEqual(self.place(nodes, "c2-mot"), ("heading", "ch/method.tex", 2))

    def test_a_title_of_several_headings_has_no_place(self):   # no document-order pick
        nodes = resolve(tree_of(node("a", "2.1 Motivation"), node("d", "Results"), node("s", "Spare")))
        for n in ("a", "d"):
            self.assertEqual(self.place(nodes, n), ("none", None, None))
            self.assertIn("several headings", nodes[n]["source"]["reason"])
        # a heading in a file the main file does not reach is not in the document
        self.assertEqual(nodes["s"]["source"]["reason"], "no heading is titled \u201cSpare\u201d in the document")

    def test_inherited_is_the_parents_place_and_says_so(self):
        nodes = resolve(tree_of(
            node("root", "Thesis (root)"),
            node("c1", "Ch. 1 -- Introduction", "root", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("c1-new", "1.3 Related work", "c1"),
            node("c1-new-a", "1.3.1 Prior art", "c1-new"),
            node("c1-m", "1.4 Method", "c1"),                  # "Method" exists, but not in chapter 1
            node("admin", "Book the room", "root")))
        for n, parent in (("c1-new", "c1"), ("c1-new-a", "c1-new"), ("c1-m", "c1")):
            src = nodes[n]["source"]
            self.assertEqual((src["how"], src["file"], src["line"], src["from"]), ("inherited", "ch/intro.tex", 1, parent), n)
            self.assertIn("in the section of its parent " + parent, src["reason"])
            self.assertNotIn("approximate", src)
        self.assertEqual(self.place(nodes, "root"), ("none", None, None))
        self.assertTrue(nodes["admin"]["source"]["missing"])
        self.assertTrue(nodes["admin"]["source"]["reason"].endswith("its parent root has no place"))

    def test_a_named_place_that_fails_has_no_place(self):   # no heading, file-top or inherited stand-in
        files = dict(FILES, **{"twice.tex": "\\section{A}\\label{sec:a}\n\\label{sec:a}\n"})
        nodes = plantree.resolve_sources(tree_of(
            node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("m", "2.2 Results", "c1", source={"file": "ch/method.tex", "label": "sec:gone"}),
            node("t", "A", "c1", source={"file": "twice.tex", "label": "sec:a"}),
            node("f", "Notes", "c1", source={"file": "ch/method.tex", "label": None}),
            node("s", "Spare", source={"file": "unused.tex", "label": None}),
            node("g", "1.1 Motivation", "c1", source={"file": "gone.tex", "label": "sec:x"})),
            files.get, files=sorted(files), main="main.tex")["nodes"]
        reason = lambda n: (nodes[n]["source"]["how"], nodes[n]["source"]["reason"])
        self.assertEqual(reason("m"), ("none", "\\label{sec:gone} occurs nowhere in ch/method.tex"))
        self.assertEqual(reason("t"), ("none", "\\label{sec:a} occurs 2 times in twice.tex"))
        self.assertEqual(reason("f"), ("none", "no heading is titled \u201cNotes\u201d in ch/method.tex"))
        self.assertEqual(reason("g"), ("none", "gone.tex is not among the sources"))
        self.assertEqual(nodes["g"]["source"]["file"], "gone.tex")
        self.assertEqual(self.place(nodes, "s"), ("heading", "unused.tex", 1))   # its named file, without a label


if __name__ == "__main__":
    unittest.main()
