"""Citation grounding records (reviewdesk/grounding.py, docs/grounding-format.md):
loading, relocating the anchors, stale records, and the bundle's grounding.json."""
import json
import os
import tempfile
import unittest

from reviewdesk import bundle, grounding
from tests import helpers
from tests.helpers import git

INTRO = ("\\section{Intro}\n"
         "Faults are found by their content~\\cite{lap19}.\n"
         "Two at once~\\citep[p.~3]{a1} and~\\cite{b2,lap19}.\n")


def record(**kw):
    out = {"id": "x", "file": "sec/intro.tex", "line": 2, "anchor": "their content~\\cite{lap19}", "key": "lap19",
           "claim": "Faults are found by their content~\\cite{lap19}.", "verdict": "grounded", "quote": "q",
           "page": 3, "explanation": "e", "checked": "2026-11-29"}
    out.update(kw)
    return out


def write(tmp, citations, papers=None):
    path = os.path.join(tmp, "cited_papers", "grounding.json")
    helpers.write(path, json.dumps({"version": 1, "papers": papers or {}, "citations": citations}))
    return path


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.files = {"sec/intro.tex": INTRO}

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, citations, text=None, **kw):
        files = dict(self.files)
        if text is not None:
            files["sec/intro.tex"] = text
        return grounding.load(write(self.tmp.name, citations), files, files.get, **kw)

    def test_missing_file_gives_no_records(self):
        self.assertEqual(grounding.load(os.path.join(self.tmp.name, "none.json"), [], lambda n: None)["citations"], [])
        self.assertEqual(grounding.load(None, [], lambda n: None), grounding.empty())
        self.assertIsNone(grounding.find_file([self.tmp.name, None]))

    def test_load_keeps_the_fields_and_places_the_cite(self):
        data = self.load([record()], )
        c = data["citations"][0]
        self.assertEqual((c["file"], c["line"], c["anchor_status"], c["stale"]), ("sec/intro.tex", 2, "found", False))
        self.assertEqual((c["verdict"], c["quote"], c["page"], c["checked"]), ("grounded", "q", 3, "2026-11-29"))
        self.assertEqual(c["cite"], {"nth": 0, "count": 1, "key_index": 0, "keys": ["lap19"]})

    def test_relocated_after_lines_were_added(self):
        c = self.load([record()], text="% new\n% lines\n" + INTRO)["citations"][0]
        self.assertEqual((c["line"], c["anchor_status"], c["stale"]), (4, "moved", False))

    def test_an_anchor_found_twice_is_not_placed(self):
        c = self.load([record()], text=INTRO + INTRO)["citations"][0]
        self.assertEqual((c["line"], c["anchor_status"], c["stale"], c["rule"], c["at"]), (None, "ambiguous", True, "c", []))
        self.assertNotIn("cite", c)
        self.assertEqual(c["stale_reason"], "the key is cited 4 times in the build's source; the record cannot be placed")

    def test_on_disk_but_not_in_the_build_the_pdf_was_built_before(self):
        built = "\\section{Intro}\nNothing cited yet.\n"
        disk = lambda name: (INTRO, "sha1") if name == "sec/intro.tex" else None
        c = self.load([record()], text=built, read_editor=disk)["citations"][0]
        self.assertEqual((c["rule"], c["line"], c["at"], c["editor"]["rule"], c["editor"]["line"], c["editor"]["stale"]),
                         ("c", None, [], "a", 2, False))
        self.assertEqual(c["stale_reason"],
                         "Not in the current PDF: it was built before this citation was added. Rebuild to place it.")
        twice = "\\section{Intro}\nOne~\\cite{lap19}.\nTwo~\\cite{x,lap19}.\n"
        c = self.load([record()], text=twice, read_editor=disk)["citations"][0]
        self.assertEqual(c["stale_reason"], "Not placed in the current PDF: it was built before the text on disk. Rebuild to place it.")

    def test_in_neither_the_build_nor_on_disk_the_citation_is_gone(self):
        gone = "\\section{Intro}\nNothing cited.\n"
        c = self.load([record()], text=gone, read_editor=lambda name: (gone, "sha1"))["citations"][0]
        self.assertEqual((c["rule"], c["editor"]["rule"]), ("c", "c"))
        self.assertEqual(c["editor"]["stale_reason"], "the citation is not in the file on disk")
        self.assertEqual(c["stale_reason"], "the citation is no longer in the file: neither in the build's source nor on disk")
        # without a file on disk to compare, the reason stays about the build's source
        self.assertEqual(self.load([record()], text=gone)["citations"][0]["stale_reason"], "the citation is not in the build's source")

    def test_which_cite_of_a_line_holds_the_key(self):
        c = self.load([record(line=3, anchor="and~\\cite{b2,lap19}", claim="Two at once")])["citations"][0]
        self.assertEqual(c["cite"], {"nth": 1, "count": 2, "key_index": 1, "keys": ["b2", "lap19"]})

    def test_a_key_cited_twice_on_a_line_is_the_cite_of_the_anchor(self):
        text = INTRO + "Short~\\cite{lap19} and still cited~\\cite{lap19}.\n"
        first, second = self.load([record(line=4, anchor="Short~\\cite{lap19}", claim="Short"),
                                   record(line=4, anchor="still cited~\\cite{lap19}", claim="still cited")],
                                  text=text)["citations"]
        self.assertEqual((first["line"], first["cite"]["nth"]), (4, 0))
        self.assertEqual((second["line"], second["cite"]["nth"], second["cite"]["count"]), (4, 1, 2))

    def test_stale_when_the_claim_changed_or_the_anchor_is_gone(self):
        edited = INTRO.replace("Faults are found", "Faults are located")
        c = self.load([record()], text=edited)["citations"][0]
        self.assertEqual((c["stale"], c["stale_reason"], c["anchor_status"]), (True, "claim changed since the check", "found"))
        gone = self.load([record(anchor="no such text \\cite{lap19}")])["citations"][0]
        self.assertEqual((gone["stale"], gone["anchor_status"], gone["line"], gone["rule"]), (True, "not found", None, "c"))
        elsewhere = self.load([record(file="sec/other.tex")])["citations"][0]
        self.assertEqual((elsewhere["stale"], elsewhere["anchor_status"]), (True, "no file"))

    def test_claim_over_a_line_break_still_matches(self):
        text = INTRO.replace("found by their", "found by\n  their")
        c = self.load([record()], text=text)["citations"][0]
        self.assertFalse(c["stale"])
        self.assertEqual(c["line"], 3)

    def test_the_editor_place_has_the_claim_spans(self):
        """editor_place: the places of the claim in the paragraph (whitespace runs match any
        whitespace run), in the editor's lines and UTF-16 columns, and the key's place in its list."""
        text = INTRO.replace("found by their", "found by\n  their")
        e = grounding.editor_place(record(), text, "s")
        self.assertEqual((e["rule"], e["stale"], e["key_index"]), ("a", False, 0))
        self.assertEqual(e["claim_spans"], [[{"line": 2, "ch": 0}, {"line": 3, "ch": len("  their content~\\cite{lap19}.")}]])
        e = grounding.editor_place(record(), INTRO.replace("Faults are found", "Faults are located"), "s")
        self.assertEqual((e["claim_spans"], e["stale"], e["stale_reason"]), ([], True, "claim changed since the check"))
        e = grounding.editor_place(record(claim="Two at once", anchor="and~\\cite{b2,lap19}", line=3), INTRO, "s")
        self.assertEqual((e["key_index"], e["claim_spans"]), (1, [[{"line": 3, "ch": 0}, {"line": 3, "ch": len("Two at once")}]]))

    def test_unknown_verdict_and_incomplete_records(self):
        data = self.load([record(verdict="maybe"), {"file": "sec/intro.tex"}, "junk"])
        self.assertEqual([c["verdict"] for c in data["citations"]], ["unavailable"])

    def test_missing_or_mismatched_paper_makes_the_record_unavailable(self):
        for status in ("missing", "mismatch"):
            path = write(self.tmp.name, [record()], papers={"lap19": {"status": status}})
            c = grounding.load(path, self.files, self.files.get)["citations"][0]
            self.assertEqual((c["verdict"], c["paper_status"]), ("unavailable", status))

    def test_path_relative_to_the_project_root(self):
        root = os.path.join(self.tmp.name, "repo")
        c = grounding.load(write(self.tmp.name, [record(file="tex/sec/intro.tex")]), self.files, self.files.get,
                           project_root=root, latex_root=os.path.join(root, "tex"))["citations"][0]
        self.assertEqual((c["file"], c["anchor_status"]), ("sec/intro.tex", "found"))

    def test_broken_file_raises(self):
        path = os.path.join(self.tmp.name, "cited_papers", "grounding.json")
        helpers.write(path, "{not json")
        with self.assertRaises(grounding.GroundingError):
            grounding.load(path, [], lambda n: None)



# The case reported on chapters/introduction.tex: one \cite of two keys, rewritten
# into two \cite commands of one key each in the same sentence.
REPORTED_BEFORE = ("The word \\emph{often} is deliberate. \n"
                   "Field studies of migrating birds report many patterns whose strength depends on conditions "
                   "that are rarely recorded \\cite{smith_alpha_2020,jones_beta_2021}, "
                   "such as the wind speed measured at dawn and the cloud cover observed at dusk.\n")
REPORTED_AFTER = ("The word \\emph{often} is deliberate. \n"
                  "Field studies of migrating birds report many patterns whose strength depends on conditions "
                  "that are rarely recorded, such as the wind speed measured at dawn "
                  "\\cite{smith_alpha_2020} or the cloud cover observed at dusk "
                  "\\cite{jones_beta_2021}. \n")
REPORTED = [{"id": i, "file": "chapters/introduction.tex", "line": 2, "key": k, "verdict": "partial",
             "anchor": "are rarely recorded \\cite{smith_alpha_2020,jones_beta_2021}",
             "claim": "Field studies of migrating birds report many patterns whose strength depends on conditions "
                      "that are rarely recorded \\cite{smith_alpha_2020,jones_beta_2021}, "
                      "such as the wind speed measured at dawn and the cloud cover observed at dusk."}
            for i, k in (("a3c19e0b7d42", "jones_beta_2021"), ("9f0b2d6e1c58", "smith_alpha_2020"))]


class FindCiteTest(unittest.TestCase):
    """find_cite's exact rules: a (the anchor, once), b (the key's only live \\cite), c (nowhere)."""

    def end_of(self, text, cite):
        """(line, ch) right after the only occurrence of `cite` in `text`."""
        self.assertEqual(text.count(cite), 1)
        end = text.index(cite) + len(cite)
        return text.count("\n", 0, end) + 1, end - (text.rfind("\n", 0, end) + 1)

    def place(self, rec, text):
        out = grounding.find_cite(rec, text)
        return out["rule"], out["line"], out["ch"], out["stale"], out["stale_reason"]

    def test_rule_a_the_anchor_once(self):
        text = INTRO + "Also~\\cite{lap19} here.\n"
        self.assertEqual(self.place(record(), text), ("a", 2, len("Faults are found by their content~\\cite{lap19}"), False, None))
        out = grounding.find_cite(record(line=3, anchor="and~\\cite{b2,lap19}", claim="Two at once"), text)
        self.assertEqual((out["rule"], out["line"], out["ch"], out["cite"]["key_index"]),
                         ("a", 3, len("Two at once~\\citep[p.~3]{a1} and~\\cite{b2,lap19}"), 1))

    def test_rule_a_keeps_the_claim_check(self):
        text = INTRO.replace("Faults are found", "Faults are located")
        self.assertEqual(self.place(record(), text),
                         ("a", 2, len("Faults are located by their content~\\cite{lap19}"), True, "claim changed since the check"))

    def test_rule_b_the_anchor_gone_and_the_key_cited_once(self):
        text = "\\section{Intro}\nFaults are found by what they hold.\nLater, at last~\\cite{lap19}.\n"
        self.assertEqual(self.place(record(), text),
                         ("b", 3, len("Later, at last~\\cite{lap19}"), True, "the sentence changed since the check"))

    def test_rule_c_the_key_cited_twice(self):
        text = "\\section{Intro}\nOne~\\cite{lap19}.\nTwo~\\cite{x,lap19}.\n"
        self.assertEqual(self.place(record(), text),
                         ("c", None, None, True, "the key is cited 2 times in the build's source; the record cannot be placed"))

    def test_rule_c_the_citation_gone(self):
        self.assertEqual(self.place(record(), "\\section{Intro}\nNothing cited.\n"),
                         ("c", None, None, True, "the citation is not in the build's source"))
        self.assertEqual(grounding.find_cite(record(), "Nothing.\n", "disk")["stale_reason"],
                         "the citation is not in the file on disk")
        self.assertEqual(self.place(record(), None)[:2], ("c", None))

    def test_a_commented_out_cite_is_not_counted(self):
        text = "% Faults are found by their content~\\cite{lap19}.\nNow they are found~\\cite{lap19}. % was \\cite{lap19}\n"
        self.assertEqual(self.place(record(), text),
                         ("b", 2, len("Now they are found~\\cite{lap19}"), True, "the sentence changed since the check"))
        out = grounding.find_cite(record(), text)
        self.assertEqual((out["cite"]["nth"], out["cite"]["count"]), (0, 2))   # citemarks.py counts the line's matches
        self.assertEqual(self.place(record(), "Costs 5\\% of their content~\\cite{lap19}.\n")[0], "a")
        self.assertEqual(self.place(record(), "\\begin{verbatim}\ntheir content~\\cite{lap19}\n\\end{verbatim}\n")[0], "c")

    def test_an_anchor_found_twice_is_never_picked(self):
        self.assertEqual(self.place(record(), "their content~\\cite{lap19} and their content~\\cite{lap19}.\n")[:2], ("c", None))
        # twice, but one is commented out: the key's only live \cite (rule b), not the anchor
        rule, line, _, stale, reason = self.place(record(), "% their content~\\cite{lap19}\nFaults: their content~\\cite{lap19}.\n")
        self.assertEqual((rule, line, stale, reason), ("b", 2, True, "the sentence changed since the check"))

    def test_the_ch_counts_utf16_units_as_the_editor_does(self):
        text = "\U0001F600 é their content~\\cite{lap19}.\n"
        self.assertEqual(self.place(record(), text)[1:3], (1, len("\U0001F600 é their content~\\cite{lap19}") + 1))

    def test_the_reported_case(self):
        for rec in REPORTED:
            self.assertEqual(grounding.find_cite(rec, REPORTED_BEFORE)["rule"], "a")
        after = {r["key"]: self.place(r, REPORTED_AFTER) for r in REPORTED}
        stale = "the sentence changed since the check"
        self.assertEqual(after["smith_alpha_2020"],
                         ("b", *self.end_of(REPORTED_AFTER, "\\cite{smith_alpha_2020}"), True, stale))
        self.assertEqual(after["jones_beta_2021"],
                         ("b", *self.end_of(REPORTED_AFTER, "\\cite{jones_beta_2021}"), True, stale))
        # the key cited again later in the chapter: no place at all, never the old line's end or another \cite
        later = REPORTED_AFTER + "\nThe flocks return each spring~\\cite{smith_alpha_2020}.\n"
        self.assertEqual(self.place(REPORTED[1], later),
                         ("c", None, None, True, "the key is cited 2 times in the build's source; the record cannot be placed"))
        self.assertEqual(self.place(REPORTED[0], later)[0], "b")


class UncheckedTest(unittest.TestCase):
    """Every live citation of the skill's commands shows its state: one item per key
    that no record grounds as the text reads now (grounding.unchecked)."""

    VARIANTS = ("Plain~\\cite{a1}, p~\\citep[see][p.~2]{b2}, t~\\citet{c3}, \\citealp{d4}, \\citealt*{e5},\n"
                "\\parencite{f6}, \\textcite{g7}, \\autocite[p.~1]{h8} and \\footcite{i9}.\n"
                "Not ours: \\nocite{n1} \\citeauthor{n2} \\mycite{n3}.\n")

    def test_every_variant_and_every_key_of_a_list(self):
        keys = [d["key"] for d in grounding.detect(self.VARIANTS)]
        self.assertEqual(keys, ["a1", "b2", "c3", "d4", "e5", "f6", "g7", "h8", "i9"])
        found = grounding.detect("Two~\\cite{x, y,z} here.\n")
        self.assertEqual([(d["key"], d["cite"]["key_index"], d["cite"]["keys"]) for d in found],
                         [("x", 0, ["x", "y", "z"]), ("y", 1, ["x", "y", "z"]), ("z", 2, ["x", "y", "z"])])
        self.assertEqual({d["ch"] for d in found}, {len("Two~\\cite{x, y,z}")})
        self.assertEqual({d["from"] for d in found}, {len("Two~")})   # where the \cite starts (the editor's column)

    def test_commented_out_and_verbatim_cites_are_skipped(self):
        text = "% old~\\cite{gone}\nLive~\\cite{kept} % and~\\cite{gone2}\n\\begin{verbatim}\n\\cite{v}\n\\end{verbatim}\n"
        self.assertEqual([d["key"] for d in grounding.detect(text)], ["kept"])

    def test_no_record_is_not_checked_and_todo_is_a_placeholder(self):
        text = "A~\\cite{lap19} and~\\citep{todo-find,TODO2}.\n"
        items = grounding.unchecked("s.tex", text, "sha1", [], "nth")
        self.assertEqual([(i["key"], i["state"], i["line"], i["cite"]["nth"]) for i in items],
                         [("lap19", "unchecked", 1, 0), ("todo-find", "placeholder", 1, 1), ("TODO2", "placeholder", 1, 1)])
        self.assertEqual((items[0]["ident"], items[0]["sha"], "previous" in items[0]), ("s.tex:1:0:lap19", "sha1", False))

    def test_fresh_record_hides_it_stale_one_becomes_previous(self):
        files = {"sec/intro.tex": INTRO}
        path = write(tempfile.mkdtemp(dir=self.tmp), [record(), record(id="y", key="a1", line=3, anchor="Two at once~\\citep[p.~3]{a1}",
                                                                claim="Something else entirely.")])
        data = grounding.load(path, files, files.get)
        pdf = grounding.unchecked_pdf(data, list(files), files.get)
        # lap19 on line 2: grounded as it reads (rule a, not stale): no item; a1: the claim changed
        by = {(i["line"], i["key"]): i for i in pdf}
        self.assertNotIn((2, "lap19"), by)
        self.assertEqual(sorted(by), [(3, "a1"), (3, "b2"), (3, "lap19")])
        prev = by[(3, "a1")]["previous"]
        self.assertEqual((prev["id"], prev["verdict"], prev["quote"], prev["stale_reason"]),
                         ("y", "grounded", "q", "claim changed since the check"))
        self.assertNotIn("previous", by[(3, "b2")])
        # the editor's side: the file on disk changed, the record placed by rule b: not checked, the record earlier
        disk = INTRO.replace("Faults are found by their content", "Faults show up").replace("{b2,lap19}", "{b2}")
        data["citations"] = [dict(c, editor=grounding.editor_place(c, disk, "s2")) for c in data["citations"]]
        ed = {(i["line"], i["key"]): i for i in grounding.unchecked_editor(data, {"sec/intro.tex": (disk, "s2")})}
        self.assertEqual(ed[(2, "lap19")]["previous"]["id"], "x")
        self.assertEqual((ed[(2, "lap19")]["state"], ed[(2, "lap19")]["sha"], ed[(2, "lap19")]["ch"]),
                         ("unchecked", "s2", len("Faults show up~\\cite{lap19}")))

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def published(self):
        directory, manifest = bundle.current_bundle(self.data, "demo")
        with open(os.path.join(directory, "grounding.json"), encoding="utf-8") as handle:
            return json.load(handle), manifest

    def test_publish_and_plan_only_read_the_records_from_the_repository_root(self):
        helpers.write(os.path.join(self.top, "tex", "sec", "intro.tex"), INTRO)
        git(self.top, "commit", "-qam", "cite")
        write(self.top, [record(file="tex/sec/intro.tex")])
        helpers.publish(self.project, self.data)
        data, manifest = self.published()
        self.assertEqual(manifest["grounding"], {"citations": 1, "stale": 0})
        self.assertEqual(data["citations"][0]["file"], "sec/intro.tex")
        write(self.top, [record(file="tex/sec/intro.tex", claim="Something else.")])
        bundle.publish(self.project, self.data, do_build=False, plan_only=True)
        data, manifest = self.published()
        self.assertEqual(manifest["grounding"], {"citations": 1, "stale": 1})

    def test_no_file_gives_an_empty_listing(self):
        helpers.publish(self.project, self.data)
        data, manifest = self.published()
        self.assertEqual((data["citations"], manifest["grounding"]), ([], {"citations": 0, "stale": 0}))

    def test_publish_lists_unchecked_citations_without_a_grounding_file(self):
        helpers.write(os.path.join(self.top, "tex", "sec", "intro.tex"), INTRO)
        git(self.top, "commit", "-qam", "cite")
        helpers.publish(self.project, self.data)
        data, _ = self.published()
        self.assertEqual([(i["file"], i["line"], i["key"], i["state"]) for i in data["unchecked"]["pdf"]],
                         [("sec/intro.tex", 2, "lap19", "unchecked"), ("sec/intro.tex", 3, "a1", "unchecked"),
                          ("sec/intro.tex", 3, "b2", "unchecked"), ("sec/intro.tex", 3, "lap19", "unchecked")])


class UnsavedTest(unittest.TestCase):
    """grounding.unsaved: the editor's icons for its unsaved text, by the server's rules."""

    def mark(self, was, now, key="knuth84", index=0, claims=()):
        return {"key": key, "key_index": index, "cite": [was, now], "claims": [list(c) for c in claims]}

    def test_restate_follows_the_key_and_the_claim(self):
        cite = "\\cite{knuth84}"
        states = grounding.unsaved("a.tex", "", [
            self.mark(cite, cite),                                   # unchanged
            self.mark(cite, "\\cite{ knuth84 }"),                    # whitespace only
            self.mark(cite, "\\cite{todo-x}"),                       # a placeholder key
            self.mark(cite, "\\cite{TODO}"),
            self.mark(cite, "\\cite{xknuth84}"),                     # another key
            self.mark(cite, "\\cite{knuth84,hoare69}"),              # a key added after it: its own key kept
            self.mark("\\cite{a,knuth84}", "\\cite{knuth84}", index=1),  # another key removed: its own key kept
            self.mark(cite, "\\cite{knu"),                           # no \\cite any more
            self.mark(cite, cite, claims=[("Some claim words.", "Some  claim\n  words.")]),
            self.mark(cite, cite, claims=[("Some claim words.", "Some reworded words.")]),
            self.mark(cite, cite, claims=[("A.", None), ("B b.", "B b.")]),
            self.mark(cite, cite, claims=[("A.", None)]),
        ])["marks"]
        self.assertEqual([(s["state"], s["key"], s["previous"]) for s in states], [
            (None, "knuth84", False), (None, "knuth84", False), ("placeholder", "todo-x", False),
            ("placeholder", "TODO", False), ("unchecked", "xknuth84", False), (None, "knuth84", False),
            (None, "knuth84", False), ("unchecked", "knuth84", False), (None, "knuth84", False),
            ("unchecked", "knuth84", True), (None, "knuth84", False), ("unchecked", "knuth84", True)])

    def test_a_key_removed_from_the_cite_keeps_the_other_grounded(self):
        before = "Intro line.\n\nPrior work shows the effect \\cite{A,B}. Other text follows.\n"
        after = before.replace("\\cite{A,B}", "\\cite{A}")
        claim = "Prior work shows the effect \\cite{A,B}."
        recs = [record(file="x.tex", line=3, anchor="shows the effect \\cite{A,B}", key=k, claim=claim, verdict=v)
                for k, v in (("A", "grounded"), ("B", "partial"))]
        # saved: A placed by its anchor with its claim unchanged; B no longer cited
        places = [grounding.editor_place(r, after, "sha") for r in recs]
        self.assertEqual([(p["rule"], p["stale"]) for p in places], [("a", False), ("c", True)])
        self.assertEqual(grounding.find_cite(recs[0], after, "disk")["anchor_status"], "found")
        data = {"citations": [dict(r, editor=p) for r, p in zip(recs, places)]}
        self.assertEqual(grounding.unchecked_editor(data, {"x.tex": (after, "sha")}), [])
        # unsaved: ",B" deleted inside the \cite while editing
        drawn = grounding.editor_place(recs[0], before, "sha")
        self.assertEqual(len(drawn["claim_spans"]), 1)
        kept = self.mark("\\cite{A,B}", "\\cite{A}", key="A", index=drawn["key_index"],
                         claims=[(claim, claim.replace("\\cite{A,B}", "\\cite{A}"))])
        reworded = self.mark("\\cite{A,B}", "\\cite{A}", key="A", index=drawn["key_index"],
                             claims=[(claim, "Prior work denies the effect \\cite{A}.")])
        states = grounding.unsaved("x.tex", after, [kept, reworded])["marks"]
        self.assertEqual([(s["state"], s["key"]) for s in states], [(None, "A"), ("unchecked", "A")])
        # the other way round: A deleted, B kept and now first in the key list
        b = grounding.unsaved("x.tex", "", [self.mark("\\cite{A,B}", "\\cite{B}", key="B", index=1)])["marks"][0]
        self.assertEqual((b["state"], b["key"], b["key_index"]), (None, "B", 0))
        # saved, a real reword: no longer grounded
        reword = after.replace("shows the effect", "denies the effect")
        data = {"citations": [dict(r, editor=grounding.editor_place(r, reword, "sha")) for r in recs]}
        self.assertEqual([(u["key"], u["state"]) for u in grounding.unchecked_editor(data, {"x.tex": (reword, "sha")})],
                         [("A", "unchecked")])

    def test_cites_are_the_live_ones_of_a_tex_file(self):
        text = ("Owls~\\cite{zz} fly, \\citep[p.~2]{todo-x,k}.\n"
                "% \\cite{gone}\n\\begin{verbatim}\n\\cite{verb}\n\\end{verbatim}\n"
                "\\nocite{skip} \\textcite{\u00e9t\u00e9} \u00e9\\cite{u}\n")
        cites = grounding.unsaved("sec/a.tex", text, [])["cites"]
        self.assertEqual([(c["line"], c["from"], c["ch"], c["key_index"], c["key"], c["state"]) for c in cites], [
            (1, 5, 14, 0, "zz", "unchecked"), (1, 20, 42, 0, "todo-x", "placeholder"), (1, 20, 42, 1, "k", "unchecked"),
            (6, 14, 28, 0, "\u00e9t\u00e9", "unchecked"), (6, 30, 38, 0, "u", "unchecked")])
        self.assertEqual([(c["line"], c["key"]) for c in cites],
                         [(d["line"], d["key"]) for d in grounding.detect(text)])
        self.assertEqual(grounding.unsaved("refs.bib", text, [])["cites"], [])


class PageRulesTest(unittest.TestCase):
    """The citation rules live only here: the page's grounding.js has no copy of them
    (it asks grounding/unsaved, which runs grounding.unsaved)."""

    def test_grounding_js_has_no_citation_rule(self):
        path = os.path.join(os.path.dirname(__file__), "..", "reviewdesk", "static", "js", "grounding.js")
        with open(path) as handle:
            code = "\n".join(line.split("//")[0].rstrip("\n") for line in handle)   # the code, not its comments
        for rule in ("cite[A-Za-z]", "todo", "verbatim", "/\\s", "squeeze", "matchAll", "RegExp",
                     "'%'", "isPlaceholder", "liveCites", "codeEnd", "SKILL_CITE", "VERBATIM"):
            self.assertNotIn(rule, code, rule)


if __name__ == "__main__":
    unittest.main()


class BibTitlesTest(unittest.TestCase):
    """The hover's fallback titles: each entry's title in the .bib files (bib_titles)."""

    def test_titles_of_the_bib_files(self):
        files = {"refs/a.bib": "@string{x = {y}}\n@inproceedings{k1,\n  booktitle = {Proc. of Things},\n"
                               "  title = {On {T}hings and \\emph{Stuff}},\n}\n"
                               "@article{k2, author = {A}, Title = \"Quoted Title\", year = 2020}\n@misc{k3, note = {none}}\n",
                 "refs/b.bib": "@article{k1, title = {Second}}\n", "main.tex": "\\cite{k1}"}
        got = grounding.bib_titles(list(files), files.get)
        self.assertEqual(got, {"k1": "On Things and Stuff", "k2": "Quoted Title"})
