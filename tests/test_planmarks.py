"""Plan markers (planmarks.py): paragraphs and marker lines, a node placed by its
marker (label > marker > heading > inherited), and the paragraph changes: an
unplanned paragraph under its section's node, a removed marker, two nodes on one
paragraph. Writing a new node's marker and plan file."""
import os
import tempfile
import unittest

from reviewdesk import planmarks, plantree
from tests.test_headings import node, tree_of

MAIN = "\\documentclass{book}\n\\begin{document}\n\\input{ch/intro}\n\\input{ch/more}\n\\end{document}\n"
INTRO = "\n".join([
    "\\chapter{Introduction}\\label{ch:intro}",            # 1
    "\\section{Motivation}",                                # 2
    "\\label{sec:motivation}",                              # 3
    "% plan: c1-mot-p1",                                    # 4
    "First paragraph,",                                     # 5
    "% a comment inside it",                                # 6
    "still the first.",                                     # 7
    "",                                                     # 8
    "Second paragraph has no marker.",                      # 9
    "",                                                     # 10
    "\\subsection{Scope}",                                  # 11
    "% plan: c1-scope-p1",                                  # 12
    "% plan: c1-scope-p2",                                  # 13
    "One paragraph, two markers.",                          # 14
    "",                                                     # 15
    "% plan: c1-stray",                                     # 16
    "",                                                     # 17
    "\\paragraph{Run-in.} A run-in heading starts prose.",   # 18
    "% plan: c1-twice",                                     # 19
    "",                                                     # 20
    "% plan: c1-twice",                                     # 21
    "Third.",                                               # 22
    "% plan: c1-ghost",                                     # 23
    "Fourth line of the third paragraph.",                  # 24
    "",
])
MORE = "No heading in this file: the section in force is Scope.\n"
FILES = {"main.tex": MAIN, "ch/intro.tex": INTRO, "ch/more.tex": MORE, "plain.tex": "\\section{Plain}\nNo marker here.\n"}


def resolve(*nodes, files=FILES):
    return plantree.resolve_sources(tree_of(*nodes), files.get, files=sorted(files), main="main.tex")


def tree():
    return resolve(
        node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
        node("c1-mot", "1.1 Motivation", "c1", source={"file": "ch/intro.tex", "label": "sec:motivation"}),
        node("c1-mot-p1", "1.1 p1 -- First", "c1-mot", place="marker"),
        node("c1-mot-p2", "1.1 p2 -- gone", "c1-mot", place="marker"),
        node("c1-scope", "1.1.1 Scope", "c1-mot"),
        node("c1-scope-p1", "1.1.1 p1", "c1-scope", place="marker"),
        node("c1-scope-p2", "1.1.1 p2", "c1-scope", place="marker"),
        node("c1-stray", "stray", "c1-scope", place="marker"),
        node("c1-twice", "twice", "c1-scope", place="marker"),
        node("c1-plain", "Plain", source={"file": "plain.tex", "label": None}))


class ScanTest(unittest.TestCase):
    def test_line_kinds(self):
        for line, kind in (("% plan: a-b", "marker"), ("% plan: a b", "comment"), (" % plan: a", "comment"),
                           ("% plan:  a", "comment"), ("   ", "blank"), ("% note", "comment"),
                           ("\\label{x}", "label"), ("\\label{x} % y", "label"),
                           ("\\section{A}", "heading"), ("\\subsection*[s]{\\textit{T} x}\\label{s:t}", "heading"),
                           ("\\paragraph{Run-in.} Text", "prose"), ("Text", "prose"), ("\\begin{itemize}", "prose")):
            self.assertEqual(planmarks.line_kind(line), kind, line)

    def test_paragraphs_and_the_markers_directly_above_them(self):
        paragraphs, markers = planmarks.scan(INTRO)
        spans = [(p["line"], p["end_line"], [m["id"] for m in p["markers"]]) for p in paragraphs]
        self.assertEqual(spans, [(5, 7, ["c1-mot-p1"]),          # a comment line does not end a paragraph
                                 (9, 9, []),
                                 (14, 14, ["c1-scope-p1", "c1-scope-p2"]),
                                 (18, 18, []),                   # a marker inside a paragraph is above no paragraph
                                 (22, 24, ["c1-twice"])])        # nor is one above a prose line inside a paragraph
        self.assertEqual([(m["id"], m["line"], m["paragraph"]) for m in markers],
                         [("c1-mot-p1", 4, 0), ("c1-scope-p1", 12, 2), ("c1-scope-p2", 13, 2), ("c1-stray", 16, None),
                          ("c1-twice", 19, None), ("c1-twice", 21, 4), ("c1-ghost", 23, None)])
        self.assertEqual(paragraphs[0]["words"], "First paragraph, still the first.")   # no comment text

    def test_only_prose_lines_make_a_paragraph(self):
        text = "\n".join([
            "% plan: a",                                        # 1
            "Prose before a display",                           # 2
            "\\begin{equation}",                                # 3
            "  x = y",                                          # 4
            "\\end{equation}",                                  # 5
            "\\[ z \\]",                                         # 6
            "and after it, one paragraph.",                     # 7
            "\\begin{figure}",                                  # 8
            "  \\centering A \\caption{Caption text.}",          # 9
            "\\end{figure}",                                    # 10
            "",                                                 # 11
            "\\begin{table}\\begin{tabular}{l}cell\\end{tabular}\\end{table}",   # 12
            "",                                                 # 13
            "\\input{ch/other}",                                # 14
            "\\begin{verbatim}",                                # 15
            "verbatim text",                                    # 16
            "\\end{verbatim}",                                  # 17
            "\\begin{tikzpicture}\\node {n};\\end{tikzpicture}",  # 18
            "",                                                 # 19
            "\\begin{figure}",                                  # 20
            "% plan: b",                                        # 21
            "Text inside a float.",                             # 22
            "\\end{figure}",                                    # 23
            "",                                                 # 24
            "\\begin{itemize}",                                 # 25
            "  \\item An item is prose.",                       # 26
            "\\end{itemize}",                                   # 27
            ""])
        paragraphs, markers = planmarks.scan(text)
        self.assertEqual([(p["line"], p["end_line"], [m["id"] for m in p["markers"]], p["words"]) for p in paragraphs],
                         [(2, 7, ["a"], "Prose before a display and after it, one"),
                          (26, 26, [], "\\item An item is prose.")])
        self.assertEqual([(m["id"], m["paragraph"]) for m in markers], [("a", 0), ("b", None)])
        # a main file's preamble is no prose
        self.assertEqual(planmarks.scan("\\documentclass{book}\nPre.\n\\begin{document}\nText.\n\\end{document}\n", True)[0][0]["line"], 4)

    def test_a_bracket_in_math_that_never_closes_is_no_optional_argument(self):
        # `\cap[` and `\in[` open half-open intervals, not optional arguments: the text after the math is prose
        text = ("% plan: a\nAt $\\nu\\in\\mathcal{V}\\cap[-\\tfrac12,\\tfrac12)^2$ and $t\\in[0,1)$.\n\n"
                "% plan: b\nA later paragraph.\n\n% plan: c\nRoot $\\sqrt[3]{x}$ here.\n")
        paragraphs, markers = planmarks.scan(text)
        self.assertEqual([(p["line"], [m["id"] for m in p["markers"]]) for p in paragraphs],
                         [(2, ["a"]), (5, ["b"]), (8, ["c"])])

    def test_crlf_lines(self):
        paragraphs, markers = planmarks.scan("% plan: a\r\nText\r\n\r\nMore\r\n")
        self.assertEqual([(p["line"], p["end_line"], len(p["markers"])) for p in paragraphs], [(2, 2, 1), (4, 4, 0)])


class PlaceTest(unittest.TestCase):
    def test_a_marker_places_its_node_at_the_paragraph(self):
        src = tree()["nodes"]["c1-mot-p1"]["source"]
        self.assertEqual((src["how"], src["file"], src["line"], src["end_line"], src["marker_line"]),
                         ("marker", "ch/intro.tex", 5, 7, 4))

    def test_precedence_label_marker_heading(self):
        files = dict(FILES, **{"x.tex": "\\section{Scope}\\label{sec:x}\n% plan: lab\n% plan: \nText.\n\n"
                                         "% plan: head\nMore.\n"})
        nodes = resolve(node("lab", "L", source={"file": "x.tex", "label": "sec:x"}),
                        node("head", "Scope", source={"file": "x.tex", "label": None}), files=files)["nodes"]
        self.assertEqual(nodes["lab"]["source"]["how"], "label")       # a label before its marker
        self.assertEqual(nodes["head"]["source"]["how"], "marker")     # a marker before the heading of its title

    def test_marker_removed(self):
        src = tree()["nodes"]["c1-mot-p2"]["source"]
        self.assertEqual((src["how"], src["reason"], src["removed"]), ("none", "marker removed", True))
        # a node without `place: marker` and no marker goes on to the heading and inherited rules
        self.assertEqual(tree()["nodes"]["c1-scope"]["source"]["how"], "heading")

    def test_marker_siblings_in_text_order(self):
        files = dict(FILES, **{"x.tex": "\\section{Scope}\n% plan: s-p3\nFirst.\n\n% plan: s-p1\nSecond.\n\n"
                                         "% plan: s-p2\nThird.\n"})
        kids = resolve(node("s", "Scope", source={"file": "x.tex", "label": None}),
                       node("s-p1", "p1", "s", place="marker"), node("s-sub", "Sub", "s"),     # in order: order
                       node("s-p2", "p2", "s", place="marker"), node("s-p3", "p3", "s", place="marker"),
                       files=files)["nodes"]["s"]["children"]
        # the marker nodes take the places they hold by order:, in their markers' order; the other keeps its place
        self.assertEqual(kids, ["s-p3", "s-sub", "s-p1", "s-p2"])

    def test_conflicts_are_no_place(self):
        nodes = tree()["nodes"]
        for node_id, reason in (("c1-scope-p1", "two nodes on one paragraph: c1-scope-p1, c1-scope-p2 above ch/intro.tex:14"),
                                ("c1-scope-p2", "two nodes on one paragraph: c1-scope-p1, c1-scope-p2 above ch/intro.tex:14"),
                                ("c1-twice", "its marker occurs 2 times (ch/intro.tex:19, ch/intro.tex:21)")):
            src = nodes[node_id]["source"]
            self.assertEqual((src["how"], src["reason"], src["conflict"]), ("none", reason, True), node_id)
        # a bare marker (followed by a blank line) is no conflict: the place of a paragraph not written yet
        src = nodes["c1-stray"]["source"]
        self.assertEqual((src["how"], src["line"], src["end_line"], src["marker_line"], src["unwritten"], src.get("conflict")),
                         ("marker", 16, 16, 16, True, None))


class CheckTest(unittest.TestCase):
    def test_paragraph_changes(self):
        placed = tree()
        out = planmarks.check(placed, sorted(FILES), FILES.get, "main.tex")
        self.assertEqual(out["files"], ["ch/intro.tex"])                # plain.tex holds no marker: not checked
        self.assertEqual([(u["file"], u["line"], u["end_line"], u["parent"]) for u in out["unplanned"]],
                         [("ch/intro.tex", 9, 9, "c1-mot"), ("ch/intro.tex", 18, 18, "c1-scope")])
        self.assertEqual(out["unplanned"][0]["words"], "Second paragraph has no marker.")
        self.assertEqual(sorted((c["line"], tuple(c["nodes"]), c["reason"]) for c in out["conflicts"]), [
            (14, ("c1-scope-p1", "c1-scope-p2"), "two nodes on one paragraph"),
            (19, ("c1-twice",), "one node on 2 markers"),
            (21, ("c1-twice",), "one node on 2 markers"),
            (23, ("c1-ghost",), "a marker naming no plan node"),
            (23, ("c1-ghost",), "a marker not followed by a paragraph")])
        self.assertEqual(out["removed"], ["c1-mot-p2"])

    def test_the_section_node_walks_up_and_follows_input(self):
        files = dict(FILES, **{"ch/more.tex": "% plan: c1-mot-p1\nTaken.\n\nIn force: Scope, no node.\n"})
        placed = resolve(node("c1", "Ch. 1 -- Introduction", source={"file": "ch/intro.tex", "label": "ch:intro"}),
                         node("c1-mot", "1.1 Motivation", "c1", source={"file": "ch/intro.tex", "label": "sec:motivation"}),
                         files=files)
        out = planmarks.check(placed, sorted(files), files.get, "main.tex")
        # more.tex has no heading: the heading in force where main.tex inputs it is the run-in
        # \paragraph (intro.tex:18), then Scope one level up, which no node holds here; then Motivation
        self.assertEqual([(u["file"], u["line"], u["parent"]) for u in out["unplanned"] if u["file"] == "ch/more.tex"],
                         [("ch/more.tex", 4, "c1-mot")])

    def test_no_section_node_is_said(self):
        files = {"main.tex": "\\begin{document}\n% plan: a\nText.\n\nMore.\n\\end{document}\n"}
        placed = plantree.resolve_sources(tree_of(node("a", "a", place="marker")), files.get, files=["main.tex"], main="main.tex")
        u = planmarks.check(placed, ["main.tex"], files.get, "main.tex")["unplanned"][0]
        self.assertEqual((u["line"], u["parent"], u["reason"]),
                         (5, None, "no plan node is placed at a heading whose section holds it"))


class WriteTest(unittest.TestCase):
    def test_insert_marker(self):
        self.assertEqual(planmarks.insert_marker("a\n\nb\nc\n", 3, "n-p1"), "a\n\n% plan: n-p1\nb\nc\n")
        self.assertEqual(planmarks.insert_marker("a\r\n\r\nb\r\n", 3, "n-p1"), "a\r\n\r\n% plan: n-p1\r\nb\r\n")

    def test_next_id_title_and_new_file(self):
        with tempfile.TemporaryDirectory() as plans:
            for name in ("par.md", "par-p1.md", "par-p3.md", "par-pX.md", "other-p9.md"):
                with open(os.path.join(plans, name), "w") as handle:
                    handle.write("---\nplan: {}\ntitle: x\n---\n".format(name[:-3]))
            self.assertEqual(planmarks.next_id(plans, "par"), "par-p4")
            self.assertEqual(planmarks.next_id(plans, "par", {"par-p7"}), "par-p8")   # an id on a marker line counts
            self.assertEqual(planmarks.title_number("1.1.3 A lesson -- x"), "1.1.3")
            self.assertEqual(planmarks.title_number("Ch. 1 -- Introduction"), "Ch. 1")
            self.assertEqual(planmarks.title_number("Root"), "")
            text = planmarks.node_text("par-p4", "par", "1.2", "Some first words", "ch/a.tex", "thesis", "trial")
            planmarks.create_file(plans, "par-p4.md", text)
            with self.assertRaises(FileExistsError):
                planmarks.create_file(plans, "par-p4.md", "other")
            self.assertEqual(sorted(n for n in os.listdir(plans) if n.startswith(".")), [])
            got = plantree.load(plans)["nodes"]["par-p4"]
            self.assertEqual((got["parent"], got["status"], got["title"], got["order"], got["place"], got["source"]),
                             ("par", "trial", "1.2 p4 -- Some first words", "4", "marker", {"file": "ch/a.tex", "label": None}))


if __name__ == "__main__":
    unittest.main()
