import os
import sys
import tempfile
import unittest

from reviewdesk import bundle, compile, repo, source
from tests import helpers
from tests.helpers import git, snapshot


class WorkingTreeSaveTest(unittest.TestCase):
    """A desk save writes the project's working-tree file: no commit, no branch."""

    def setUp(self):
        helpers.bundle_clock(self)   # publishes again at once
        self.tmp = tempfile.TemporaryDirectory()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        self.manifest = helpers.publish(self.project, self.data)
        self.src = source.Source.at(self.project["latex_root"])
        self.file = os.path.join(self.top, "tex", "sec", "intro.tex")

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, text, path="sec/intro.tex", sha=None):
        if sha is None:
            sha = self.src.read(path)[1]
        return self.src.save(path, text, sha)

    def refs(self):
        return git(self.top, "for-each-ref", "--format=%(refname) %(objectname)")

    def test_save_writes_the_working_tree_only(self):
        refs, head = self.refs(), git(self.top, "rev-parse", "HEAD")
        out = self.save(helpers.INTRO.replace("First", "The first"))
        self.assertTrue(out["changed"])
        with open(self.file) as handle:
            self.assertEqual(handle.read(), helpers.INTRO.replace("First", "The first"))
        self.assertEqual(out["sha"], self.src.read("sec/intro.tex")[1])
        self.assertEqual(git(self.top, "status", "--porcelain"), "M tex/sec/intro.tex")
        self.assertEqual((self.refs(), git(self.top, "rev-parse", "HEAD")), (refs, head))   # no commit, no branch
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "")
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.file)) if "review-desk" in n], [])

    def test_the_file_mode_is_kept(self):
        os.chmod(self.file, 0o640)
        self.save(helpers.INTRO + "more\n")
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o640)

    def test_a_change_on_disk_since_loading_is_a_conflict_and_writes_nothing(self):
        loaded = self.src.read("sec/intro.tex")[1]
        helpers.write(self.file, helpers.INTRO + "from VS Code\n")
        with self.assertRaises(repo.Conflict):
            self.save(helpers.INTRO + "from the desk\n", sha=loaded)
        with open(self.file) as handle:
            self.assertEqual(handle.read(), helpers.INTRO + "from VS Code\n")
        os.unlink(self.file)
        with self.assertRaises(repo.Conflict):
            self.save("x", sha=loaded)
        self.assertFalse(os.path.exists(self.file))

    def test_edits_apart_from_a_change_on_disk_are_merged_into_it(self):
        base, loaded = helpers.INTRO, self.src.read("sec/intro.tex")[1]
        helpers.write(self.file, base.replace("Intro", "Introduction"))   # an agent's edit
        mine = base.replace("Second", "The second")
        both = base.replace("Intro", "Introduction").replace("Second", "The second")
        self.assertEqual(self.src.merge("sec/intro.tex", base, mine)["text"], both)
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        self.assertEqual((out["text"], out["changed"]), (both, True))
        with open(self.file) as handle:
            self.assertEqual(handle.read(), both)

    SECTION = ("\\section{Bands}\n\\label{sec:bands}\n\n"
               "% plan: p1\nOpening one.\nOpening two.\nOpening three.\n\n"
               "\\paragraph{Choice.}\n% plan: p2\nChoice one.\nChoice two.\n\n"
               "\\paragraph{Prior.}\n% plan: p3\nPrior one.\nPrior two.\n")

    def write_section(self):
        helpers.write(self.file, self.SECTION)
        return self.SECTION, self.src.read("sec/intro.tex")[1]

    def test_edits_in_paragraphs_next_to_each_other_both_merge(self):
        # an agent rewrites the second paragraph on disk while the editor changed the
        # last line of the first, one blank line between them (git merge-file refused this)
        base, loaded = self.write_section()
        helpers.write(self.file, base.replace("Choice one.\n", "The agent's choice.\n"))
        mine = base.replace("Opening three.", "Opening three, edited.").replace("Prior two.", "Prior two, edited.")
        both = mine.replace("Choice one.\n", "The agent's choice.\n")
        merged = self.src.merge("sec/intro.tex", base, mine)
        self.assertEqual((merged["text"], merged.get("conflicts")), (both, []))
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        self.assertEqual((out["text"], out.get("conflicts"), out["changed"]), (both, [], True))
        with open(self.file) as handle:
            self.assertEqual(handle.read(), both)
        # and the other way round: the agent's paragraph above the editor's, a heading between
        base, loaded = self.write_section()
        helpers.write(self.file, base.replace("Opening three.", "The agent's opening."))
        mine = base.replace("\\paragraph{Choice.}", "\\paragraph{A choice.}").replace("Choice one.", "My choice.")
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        self.assertEqual((out["text"], out.get("conflicts")),
                         (mine.replace("Opening three.", "The agent's opening."), []))

    def test_a_paragraph_added_on_disk_next_to_an_edited_heading_merges(self):
        # an agent adds a paragraph (with its plan marker) right above the paragraph whose
        # \paragraph heading the editor changed: git merge-file called these one overlap
        base, loaded = self.write_section()
        added = "% plan: new\nThe agent's new paragraph.\n\n"
        helpers.write(self.file, base.replace("\\paragraph{Choice.}", added + "\\paragraph{Choice.}"))
        mine = base.replace("\\paragraph{Choice.}", "\\paragraph{A better choice.}")
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        both = mine.replace("\\paragraph{A better choice.}", added + "\\paragraph{A better choice.}")
        self.assertEqual((out["text"], out.get("conflicts")), (both, []))
        with open(self.file) as handle:
            self.assertEqual(handle.read(), both)
        # both add a paragraph in the same gap: both are kept, the disk's first
        base, loaded = self.write_section()
        helpers.write(self.file, base.replace("\\paragraph{Choice.}", added + "\\paragraph{Choice.}"))
        mine = base.replace("\\paragraph{Choice.}", "My new paragraph.\n\n\\paragraph{Choice.}")
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        self.assertEqual((out["text"], out.get("conflicts")),
                         (base.replace("\\paragraph{Choice.}", added + "My new paragraph.\n\n\\paragraph{Choice.}"), []))

    def test_a_paragraph_both_changed_conflicts_alone_and_the_rest_is_saved(self):
        base, loaded = self.write_section()
        theirs = base.replace("Choice two.", "The agent's choice two.").replace("Prior one.", "The agent's prior.")
        helpers.write(self.file, theirs)
        mine = base.replace("Choice one.", "My choice one.").replace("Opening one.", "My opening.")
        out = self.src.save("sec/intro.tex", mine, loaded, base)
        written = theirs.replace("Opening one.", "My opening.")          # the paragraph both changed: the disk's
        editor = written.replace("\\paragraph{Choice.}\n% plan: p2\nChoice one.\nThe agent's choice two.\n",
                                 "\\paragraph{Choice.}\n% plan: p2\nMy choice one.\nChoice two.\n")
        self.assertEqual((out["text"], out["changed"]), (written, True))
        self.assertEqual(out.get("editor"), editor)                       # the editor keeps mine there
        self.assertEqual(out.get("conflicts"), [{"start": 9, "end": 12}])  # \paragraph{Choice.} .. Choice two.
        with open(self.file) as handle:
            self.assertEqual(handle.read(), written)
        merged = self.src.merge("sec/intro.tex", base, mine)              # the editor's merge onto the disk
        self.assertEqual((merged["text"], merged["conflicts"]), (editor, [{"start": 9, "end": 12}]))
        # a second save from the written text keeps the editor's paragraph: nothing is lost
        out = self.src.save("sec/intro.tex", editor, out["sha"], written)
        self.assertEqual((out["text"], out["conflicts"]), (editor, []))

    def test_the_same_change_on_both_sides_is_no_conflict(self):
        base, loaded = self.write_section()
        helpers.write(self.file, base.replace("Choice one.", "Choice 1."))
        out = self.src.save("sec/intro.tex", base.replace("Choice one.", "Choice 1."), loaded, base)
        self.assertEqual(out.get("conflicts"), [])

    def test_an_all_or_nothing_save_is_refused_only_where_it_conflicts(self):
        base, loaded = self.write_section()
        theirs = base.replace("Prior one.", "The agent's prior.")
        helpers.write(self.file, theirs)
        out = self.src.save("sec/intro.tex", base.replace("Choice one.", "x"), loaded, base, partial=False)
        self.assertEqual(out["text"], theirs.replace("Choice one.", "x"))
        with self.assertRaises(repo.Conflict) as caught:
            self.src.save("sec/intro.tex", base.replace("Prior two.", "y"), loaded, base, partial=False)
        self.assertIn("lines 14-17", str(caught.exception))
        with open(self.file) as handle:
            self.assertEqual(handle.read(), theirs.replace("Choice one.", "x"))

    def test_a_base_that_is_not_the_blob_loaded_is_refused(self):
        base, loaded = helpers.INTRO, self.src.read("sec/intro.tex")[1]
        theirs = base.replace("Second", "Other")
        helpers.write(self.file, theirs)
        with self.assertRaises(repo.Conflict):
            self.src.save("sec/intro.tex", base.replace("First", "1st"), loaded, base + "x")
        with open(self.file) as handle:
            self.assertEqual(handle.read(), theirs)

    def test_unchanged_text_writes_nothing(self):
        before = os.stat(self.file).st_mtime_ns
        self.assertFalse(self.save(helpers.INTRO)["changed"])
        self.assertEqual(os.stat(self.file).st_mtime_ns, before)

    def test_paths_cannot_leave_the_repository(self):
        os.symlink(os.path.join(self.tmp.name, "outside.txt"), os.path.join(self.top, "tex", "link.tex"))
        for path in ("../../../outside.txt", "/etc/passwd", "../.git/config", "../README/../../x", "link.tex"):
            with self.assertRaises(repo.RepoError):
                self.src.save(path, "x", "0" * 40)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "outside.txt")))


class SnapshotRepoTest(unittest.TestCase):
    """The app's own repository holds refs/desk/published only, never a branch."""

    def setUp(self):
        helpers.bundle_clock(self)   # publishes again at once
        self.tmp = tempfile.TemporaryDirectory()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        self.before = snapshot(self.top)
        self.manifest = helpers.publish(self.project, self.data)
        self.work = repo.Repo(self.data, "demo")

    def tearDown(self):
        self.tmp.cleanup()

    def test_published_is_the_projects_own_commit_and_there_are_no_branches(self):
        head = git(self.top, "rev-parse", "HEAD")
        self.assertEqual(self.manifest["source"]["commit"], head)
        self.assertEqual(self.manifest["source"]["prefix"], "tex")
        self.assertEqual(self.work.rev(repo.PUBLISHED), head)
        self.assertEqual(git(self.work.dir, "for-each-ref", "refs/heads"), "")
        self.assertTrue(self.work.state()["shared_history"])
        self.assertEqual(self.work.state()["legacy_review"], 0)
        self.assertEqual(snapshot(self.top), self.before)
        self.assertEqual(git(self.top, "branch", "--format=%(refname:short)").split(),
                         [git(self.top, "rev-parse", "--abbrev-ref", "HEAD")])

    def test_uncommitted_sources_become_one_commit_on_top(self):
        helpers.write(os.path.join(self.top, "tex", "sec", "intro.tex"), helpers.INTRO + "not committed yet\n")
        manifest = helpers.publish(self.project, self.data)
        self.assertTrue(manifest["source"]["dirty"])
        head = git(self.top, "rev-parse", "HEAD")
        self.assertEqual(git(self.work.dir, "rev-parse", repo.PUBLISHED + "^"), head)
        self.assertTrue(git(self.work.dir, "show", repo.PUBLISHED + ":tex/sec/intro.tex").endswith("not committed yet"))


class LegacyReviewBranchTest(unittest.TestCase):
    """A repository from before: non-bare, on branch review with an unpulled save.
    A publish leaves both branches as they were and counts the save."""

    def setUp(self):
        helpers.bundle_clock(self)   # publishes again at once

    def test_old_repository_keeps_its_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            work = repo.Repo(data, "demo")
            os.makedirs(work.dir)
            git(tmp, "init", "-q", work.dir)
            git(work.dir, "symbolic-ref", "HEAD", "refs/heads/review")
            git(work.dir, "fetch", "-q", top, "HEAD")
            head = git(top, "rev-parse", "HEAD")
            git(work.dir, "update-ref", "refs/heads/published", head)
            git(work.dir, "reset", "-q", "--hard", head)
            helpers.write(os.path.join(work.dir, "tex", "sec", "intro.tex"), helpers.INTRO + "saved in the old desk\n")
            git(work.dir, "commit", "-q", "-am", "Edit sec/intro.tex")
            review = git(work.dir, "rev-parse", "refs/heads/review")
            helpers.write(os.path.join(top, "tex", "main.tex"), "% changed upstream\n")
            git(top, "commit", "-q", "-am", "upstream change")
            state = bundle.activate(data, "demo", helpers.publish(project, data)["bundle_id"])
            self.assertEqual(state["legacy_review"], 1)
            self.assertEqual(git(work.dir, "rev-parse", "refs/heads/review"), review)
            self.assertEqual(git(work.dir, "rev-parse", "refs/heads/published"), head)
            self.assertEqual(work.rev(repo.PUBLISHED), git(top, "rev-parse", "HEAD"))
            self.assertEqual(work.resolve("HEAD"), git(top, "rev-parse", "HEAD"))


class SnapshotModeTest(unittest.TestCase):
    """A project that is not in git: published is a chain of snapshot commits."""

    def setUp(self):
        helpers.bundle_clock(self)   # publishes again at once

    def test_publish_and_republish(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp, in_git=False)
            manifest = helpers.publish(project, data)
            self.assertIsNone(manifest["source"]["commit"])
            work = repo.Repo(data, "demo")
            self.assertFalse(work.state()["shared_history"])
            self.assertEqual(sorted(f["path"] for f in manifest["source"]["files"]), ["main.tex", "sec/intro.tex"])
            helpers.write(os.path.join(top, "tex", "main.tex"), "% v2\n")
            helpers.publish(project, data)
            self.assertEqual(work.show(work.resolve("HEAD"), "main.tex"), "% v2\n")
            self.assertEqual(int(git(work.dir, "rev-list", "--count", repo.PUBLISHED)), 2)
            self.assertEqual(git(work.dir, "for-each-ref", "refs/heads"), "")


class BecomesGitTest(unittest.TestCase):
    def setUp(self):
        helpers.bundle_clock(self)   # publishes again at once

    def test_project_put_in_git_after_the_first_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp, in_git=False)
            helpers.publish(project, data)
            git(tmp, "init", "-q", top)
            git(top, "add", "-A")
            git(top, "commit", "-q", "-m", "now in git")
            helpers.publish(project, data)
            work = repo.Repo(data, "demo")
            self.assertTrue(work.state()["shared_history"])
            self.assertEqual(work.rev(repo.PUBLISHED), git(top, "rev-parse", "HEAD"))


class BundleTest(unittest.TestCase):
    def test_bundle_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            manifest = helpers.publish(project, data)
            directory, current = bundle.current_bundle(data, "demo")
            self.assertEqual(current["bundle_id"], manifest["bundle_id"])
            self.assertEqual(sorted(os.listdir(directory)),
                             ["bib.json", "citemarks.json", "commentmarks.json", "document.pdf", "grounding.json", "hitl.json", "labels.json", "linemarks.json", "manifest.json", "plan.json", "source", "wordmarks.json.gz"])
            self.assertEqual(sorted(f["path"] for f in manifest["source"]["files"]), ["main.tex", "sec/intro.tex"])
            self.assertFalse(manifest["synctex"]["available"])
            self.assertEqual((manifest["plan"]["nodes"], manifest["hitl"]["items"]), (2, 1))
            self.assertEqual([m["project"] for m in bundle.list_projects(data)], ["demo"])

    def test_plan_only_refresh_keeps_pdf_and_sources(self):
        helpers.bundle_clock(self)   # refreshes at once
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            first = helpers.publish(project, data)
            helpers.write(os.path.join(project["plan_dir"], "02-new.md"), "---\nplan: 02-new\nparent: 00-root\nstatus: backlog\ntitle: New\n---\n")
            directory, manifest = bundle.refresh_bundle(project, data)
            bundle.activate(data, "demo", manifest["bundle_id"])
            self.assertEqual(manifest["plan"]["nodes"], 3)
            self.assertEqual(manifest["pdf"], first["pdf"])
            self.assertEqual(manifest["refreshed_from"], first["bundle_id"])
            self.assertTrue(os.path.isfile(os.path.join(directory, "source", "sec", "intro.tex")))

    def test_refreshes_in_one_second_get_their_own_bundles(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            first = helpers.publish(project, data)
            with open(os.path.join(bundle.current_bundle(data, "demo")[0], "plan.json")) as handle:
                plan = handle.read()
            helpers.write(os.path.join(project["plan_dir"], "02-new.md"), "---\nplan: 02-new\nparent: 00-root\ntitle: New\n---\n")
            ids = [bundle.publish(project, data, plan_only=True)[1]["bundle_id"] for _ in range(2)]
            self.assertEqual(len({first["bundle_id"]} | set(ids)), 3)
            base = bundle.bundles_dir(data, "demo")
            self.assertEqual(sorted(n for n in os.listdir(base) if n != "current"), sorted([first["bundle_id"]] + ids))
            # the first bundle's plan.json is its own, not rewritten through a hard link
            with open(os.path.join(base, first["bundle_id"], "plan.json")) as handle:
                self.assertEqual(handle.read(), plan)

    def test_publish_to_another_data_directory_prunes_the_outgoing_copies(self):
        helpers.bundle_clock(self)   # publishes again at once
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            remote = os.path.join(tmp, "remote")
            command = "{} {}".format(sys.executable, compile.LAUNCHER)
            ids = [bundle.publish(project, data, do_build=False, to=":" + remote, remote_command=command)[1]["bundle_id"]
                   for _ in range(bundle.KEEP_BUNDLES + 1)]
            self.assertEqual(sorted(os.listdir(os.path.join(data, "outgoing", "demo"))), ids[1:])
            self.assertEqual(bundle.current_bundle(remote, "demo")[1]["bundle_id"], ids[-1])

    def test_a_failed_build_leaves_no_staging_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            project["pdf"] = os.path.join(tmp, "missing.pdf")
            with self.assertRaises(bundle.PublishError):
                helpers.publish(project, data)
            self.assertEqual(os.listdir(bundle.bundles_dir(data, "demo")), [])


if __name__ == "__main__":
    unittest.main()
