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


def node(node_id, title, parent=None, source=None):
    return {"id": node_id, "title": title, "parent": parent, "children": [], "source": source,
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
    def test_heading_scoped_by_the_ancestor(self):
        nodes = resolve(tree_of(
            node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("c1-mot", "1.1 Motivation", "c1"),
            node("c1-hist", "1.1.1 A lesson from history -- the parallel postulate", "c1-mot"),
            node("c1-scope", "1.2 The scope of the thesis", "c1"),
            node("c1-scope-res", "1.2.1 Results", "c1-scope"),
            node("c2", "Ch. 2 Method"),
            node("c2-mot", "2.1 Motivation", "c2")))
        self.assertEqual(nodes["c1"]["source"]["how"], "label")
        place = lambda n: (nodes[n]["source"]["how"], nodes[n]["source"]["file"], nodes[n]["source"]["line"],
                           nodes[n]["source"].get("match"))
        self.assertEqual(place("c1-mot"), ("heading", "ch/intro.tex", 2, "exact"))
        self.assertEqual(place("c1-hist"), ("heading", "ch/intro.tex", 4, "partial"))
        self.assertEqual(place("c1-scope"), ("heading", "ch/intro.tex", 5, "fuzzy"))
        # "Results" is a section of chapter 2 too; inside 1.2 it is the paragraph
        self.assertEqual(place("c1-scope-res"), ("heading", "ch/intro.tex", 6, "exact"))
        self.assertEqual(place("c2"), ("heading", "ch/method.tex", 1, "exact"))
        self.assertEqual(place("c2-mot"), ("heading", "ch/method.tex", 2, "exact"))
        self.assertNotIn("approximate", nodes["c2-mot"]["source"])

    def test_ambiguity_goes_to_document_order(self):
        nodes = resolve(tree_of(
            node("a", "2.1 Motivation"), node("c", "Motivation"), node("d", "Results"), node("e", "2.2 Results")))
        at = lambda n: (nodes[n]["source"]["file"], nodes[n]["source"]["line"], nodes[n]["source"].get("candidates"))
        self.assertEqual(at("a"), ("ch/intro.tex", 2, 2))           # the number is not used: the first one
        self.assertEqual(at("c"), ("ch/intro.tex", 2, 2))
        self.assertEqual(at("d"), ("ch/intro.tex", 6, 3))           # "Results." paragraph comes first
        self.assertEqual(at("e"), ("ch/intro.tex", 6, 3))

    def test_no_heading_inherits_the_nearest_placed_ancestor(self):
        nodes = resolve(tree_of(
            node("root", "Thesis (root)"),
            node("c1", "Ch. 1 -- Introduction", "root", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("c1-new", "1.3 Related work", "c1"),
            node("c1-new-a", "1.3.1 Prior art", "c1-new"),
            node("c1-fix", "Ch. 1 small fixes -- TODO citations", "c1"),
            node("admin", "Book the room", "root")))
        for n in ("c1-new", "c1-new-a", "c1-fix"):
            self.assertEqual(nodes[n]["source"], {"file": "ch/intro.tex", "line": 1, "how": "inherited",
                                                  "approximate": True, "from": "c1", "label": None}, n)
        self.assertIsNone(nodes["root"]["source"])
        self.assertIsNone(nodes["admin"]["source"])

    def test_heading_outside_every_ancestor_is_not_taken(self):
        # "Method" exists, but not inside chapter 1, the node's placed ancestor
        nodes = resolve(tree_of(
            node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
            node("c1-m", "1.4 Method", "c1")))
        self.assertEqual(nodes["c1-m"]["source"]["how"], "inherited")

    def test_label_not_found_falls_back_to_the_heading_in_its_file(self):
        nodes = resolve(tree_of(
            node("m", "2.2 Results", source={"file": "ch/method.tex", "label": "sec:gone"}),
            node("s", "Spare", source={"file": "unused.tex", "label": None}),
            node("g", "1.1 Motivation", source={"file": "gone.tex", "label": "sec:x"})))
        self.assertEqual((nodes["m"]["source"]["how"], nodes["m"]["source"]["file"], nodes["m"]["source"]["line"]),
                         ("heading", "ch/method.tex", 3))
        self.assertEqual((nodes["s"]["source"]["how"], nodes["s"]["source"]["line"]), ("heading", 1))
        # a file that is gone: its heading is found elsewhere, and the named file is kept
        self.assertEqual((nodes["g"]["source"]["how"], nodes["g"]["source"]["file"]), ("heading", "ch/intro.tex"))
        self.assertEqual(nodes["g"]["source"]["declared"], {"file": "gone.tex", "label": "sec:x"})


if __name__ == "__main__":
    unittest.main()
