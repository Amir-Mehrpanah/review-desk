"""Commit from the desk into the project's own repository, and HEAD for the diff
gutter meaning that repository's HEAD now (source.py)."""
import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from reviewdesk import anchor, cli, diff, server, store
from tests import helpers
from tests.helpers import Client, git
from tests.test_diff import HEAD_M, OPENING_M, WORK_M

PATH = "sec/intro.tex"


class ApplyHunksTest(unittest.TestCase):
    def test_one_hunk_of_two(self):
        head, work = "a\nb\nc\nd\n", "A\nb\nc\nD\n"
        first, second = diff.hunks(head, work)
        self.assertEqual(diff.apply_hunks(head, work, [second]), "a\nb\nc\nD\n")
        self.assertEqual(diff.apply_hunks(head, work, [first, second]), work)

    def test_insert_and_delete(self):
        head, work = "a\nb\nc\n", "a\nnew\nb\n"
        self.assertEqual(diff.apply_hunks(head, work, diff.hunks(head, work)), work)

    def test_mismatch(self):
        head = "a\nb\nc\n"
        hunk = diff.hunks(head, "a\nB\nc\n")[0]
        with self.assertRaises(diff.Mismatch):
            diff.apply_hunks(head, "a\nb\nc\n", [hunk])          # the working tree lost the new line
        with self.assertRaises(diff.Mismatch):
            diff.apply_hunks(head, "x\na\nB\nc\n", [hunk])       # it moved
        deleted = diff.hunks(head, "a\nc\n")[0]
        self.assertFalse(diff.current([deleted], head, head))     # a deletion that is not in the working tree:
        self.assertTrue(diff.current([deleted], head, "a\nc\n"))  # no hunk of it now (Commit and Discard check)
        self.assertFalse(diff.current([hunk], head, "x\na\nB\nc\n"))


class QueueCommitTest(unittest.TestCase):
    """`review-desk queue commit`: the hunks on the comment's units (its paragraphs), and nothing else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        git(self.top, "config", "user.name", "Owner")
        git(self.top, "config", "user.email", "owner@example.org")
        entry = {k: v for k, v in self.project.items() if k != "id"}
        self.cfg = helpers.make_config(self.tmp.name, {"demo": entry}, self.data)
        self.store = store.Store(self.cfg.data_dir, "demo")
        self.file = os.path.join(self.top, "tex", PATH)

    def given(self, head, work):
        helpers.write(self.file, head)
        git(self.top, "commit", "-q", "--allow-empty", "-am", "head")
        helpers.write(self.file, work)
        self.head = git(self.top, "rev-parse", "HEAD")
        self.work = work

    def comment(self, line):
        with open(self.file) as handle:
            body = handle.read()
        return self.store.add_thread("amir", anchor.make(body, PATH, line, line), "@claude commit this paragraph")["id"]

    def commit(self, thread):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", self.cfg.path, "queue", "commit", "demo", thread])
        return code, out.getvalue() + err.getvalue()

    def committed(self):
        return git(self.top, "show", "HEAD:tex/" + PATH) + "\n"

    def assert_committed(self, code, out, text, lines):
        self.assertEqual(code, 0, out)
        self.assertIn("on {}:{}".format(PATH, lines), out)
        self.assertEqual(self.committed(), text)
        self.assertEqual(git(self.top, "log", "-1", "--format=%s"), "Review desk: {}:{}".format(PATH, lines))
        self.assertEqual(git(self.top, "rev-parse", "HEAD~1"), self.head)
        self.assert_untouched()

    def assert_untouched(self):
        with open(self.file) as handle:
            self.assertEqual(handle.read(), self.work)
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "")

    def head_lines(self, at, inserted):
        """HEAD_M with these lines put before its line `at`."""
        old = HEAD_M.split("\n")
        return "\n".join(old[:at - 1] + inserted + old[at - 1:])

    def test_a_new_paragraph_of_a_section_rewritten_wholesale(self):
        self.given(HEAD_M, WORK_M)
        work = WORK_M.split("\n")
        self.assert_committed(*self.commit(self.comment(14)), self.head_lines(5, work[11:17]), "12-17")

    def test_a_comment_on_the_heading_commits_its_paragraph(self):
        self.given(HEAD_M, WORK_M)
        work = WORK_M.split("\n")
        self.assert_committed(*self.commit(self.comment(6)), self.head_lines(5, work[5:11]), "6-11")

    def test_the_opening_replaces_the_old_opening_only(self):
        self.given(HEAD_M, WORK_M)
        rest = HEAD_M.split("\n", 4)[4]
        self.assert_committed(*self.commit(self.comment(4)), OPENING_M + "\n" + rest, "1-5")

    def test_refused_when_a_change_reaches_beyond_the_paragraphs(self):
        self.given(HEAD_M, WORK_M)
        thread = self.comment(14)
        whole = lambda old, new, rng, *units: [diff._hunk(old, new, *rng)]      # git's one hunk, unsplit
        with mock.patch.object(diff, "split", whole):
            code, out = self.commit(thread)
        self.assertEqual(code, 1)
        self.assertIn("the change on lines 1-22 reaches beyond lines 12-17", out)
        self.assertIn("nothing was committed", out)
        self.assertEqual(git(self.top, "rev-parse", "HEAD"), self.head)
        self.assert_untouched()

    def test_small_hunks_and_no_change(self):
        work = helpers.INTRO.replace("First paragraph.", "First, edited.") + "\nThird, new.\n"
        self.given(helpers.INTRO, work)
        self.assert_committed(*self.commit(self.comment(3)), helpers.INTRO.replace("First paragraph.", "First, edited."), "3")
        code, out = self.commit(self.comment(5))                    # the second paragraph has no change
        self.assertEqual(code, 1)
        self.assertIn("no change against HEAD on sec/intro.tex:5-6", out)
        self.assert_untouched()


class SourceCase(unittest.TestCase):
    """A server whose config names a temp repository with two uncommitted hunks."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = self.tmp.name
        self.project, self.data, self.top = helpers.make_project(tmp)
        git(self.top, "config", "user.name", "Owner")
        git(self.top, "config", "user.email", "owner@example.org")
        entry = {k: v for k, v in self.project.items() if k != "id"}
        self.cfg = helpers.make_config(tmp, {"demo": entry}, self.data)
        self.file = os.path.join(self.top, "tex", PATH)
        # two uncommitted hunks in the working tree, built into the bundle
        self.edited = helpers.INTRO.replace("First paragraph.", "First paragraph, edited.") + "Third.\n"
        helpers.write(self.file, self.edited)
        helpers.publish(self.cfg.project("demo"), self.data)
        self.server, base = server.start_in_thread(self.data, config=self.cfg)
        self.client = Client(base)
        self.client.login("Ann Lee")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def hunks(self):
        status, body, _ = self.client.call("/api/p/demo/diff?path=" + PATH)
        self.assertEqual(status, 200, body)
        return body

    def commit(self, **body):
        return self.client.call("/api/p/demo/commit", dict({"path": PATH, "message": "Review desk: test"}, **body))


class CommitEndpointTest(SourceCase):
    """POST /api/p/P/commit and GET .../diff with a config naming a temp repository."""

    def test_commit_one_hunk_of_two_and_head_moves(self):
        body = self.hunks()
        self.assertTrue(body["can_commit"])
        self.assertEqual(len(body["hunks"]), 2)
        status, out, _ = self.commit(hunk=body["hunks"][1], message="Review desk: sec/intro.tex:6")
        self.assertEqual(status, 200, out)
        self.assertEqual(out["commit"], git(self.top, "rev-parse", "HEAD"))
        self.assertEqual(git(self.top, "log", "-1", "--format=%s"), "Review desk: sec/intro.tex:6")
        self.assertEqual(git(self.top, "show", "--name-only", "--format=", "HEAD"), "tex/" + PATH)
        self.assertIn("Third.", git(self.top, "show", "HEAD:tex/" + PATH))
        self.assertNotIn("edited", git(self.top, "show", "HEAD:tex/" + PATH))
        with open(self.file) as handle:
            self.assertEqual(handle.read(), self.edited)               # the working tree is untouched
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "")
        after = self.hunks()                                           # no publish: the marker is gone
        self.assertEqual([h["new"] for h in after["hunks"]], [["First paragraph, edited."]])
        self.assertEqual(after["rev"], out["commit"])

    def test_pieces_of_one_git_hunk_commit_and_discard_alone(self):
        helpers.write(self.file, HEAD_M)
        git(self.top, "commit", "-q", "-am", "a section")
        helpers.write(self.file, WORK_M)                              # rewritten wholesale: one git hunk
        body = self.hunks()
        self.assertEqual([h["kind"] for h in body["hunks"]], ["modified", "added", "added", "added"] + ["deleted"] * 8)
        status, out, _ = self.commit(hunk=body["hunks"][2])           # New 1, between two other pieces
        self.assertEqual(status, 200, out)
        old, work = HEAD_M.split("\n"), WORK_M.split("\n")
        self.assertEqual(git(self.top, "show", "HEAD:tex/" + PATH) + "\n", "\n".join(old[:4] + work[11:17] + old[4:]))
        body = self.hunks()
        self.assertEqual(len(body["hunks"]), 11)
        deleted = body["hunks"][3]                                    # Old 0's deletion, right after New 2
        self.assertEqual((deleted["kind"], deleted["old"][0]), ("deleted", "\\paragraph{Old 0.}"))
        status, out, _ = self.client.call("/api/p/demo/discard", {"path": PATH, "sha": body["sha"], "hunk": deleted})
        self.assertEqual(status, 200, out)
        with open(self.file) as handle:
            back = handle.read()
        self.assertEqual(back, WORK_M + "\n".join(old[4:10]) + "\n")     # Old 0 back (with its blank line), at its place
        self.assertEqual(len(self.hunks()["hunks"]), 10)

    def test_commit_file(self):
        status, out, _ = self.commit(all=True)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["hunks"], 2)
        self.assertEqual(self.hunks()["hunks"], [])
        self.assertEqual(git(self.top, "status", "--porcelain"), "")

    def test_refused_when_the_working_tree_no_longer_has_the_lines(self):
        hunk = self.hunks()["hunks"][1]
        head = git(self.top, "rev-parse", "HEAD")
        helpers.write(self.file, "% moved down\n" + self.edited)          # the lines are there, a line lower
        status, out, _ = self.commit(hunk=hunk)
        self.assertEqual(status, 409, out)
        self.assertIn("differs from the desk", out["error"])
        helpers.write(self.file, helpers.INTRO)                          # gone
        status, out, _ = self.commit(hunk=hunk)
        self.assertEqual(status, 409, out)
        self.assertIn("differs from the desk", out["error"])
        self.assertEqual(git(self.top, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "")

    def test_refused_when_the_index_has_staged_changes(self):
        hunk = self.hunks()["hunks"][0]
        helpers.write(os.path.join(self.top, "README"), "staged by someone\n")
        git(self.top, "add", "README")
        head = git(self.top, "rev-parse", "HEAD")
        status, out, _ = self.commit(hunk=hunk)
        self.assertEqual(status, 409, out)
        self.assertIn("staged changes", out["error"])
        self.assertEqual(git(self.top, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "README")   # left as it was

    def test_needs_login_message_and_a_known_file(self):
        hunk = self.hunks()["hunks"][0]
        self.assertEqual(Client(self.client.base).call("/api/p/demo/commit", {"path": PATH, "message": "x", "hunk": hunk})[0], 401)
        self.assertEqual(self.commit(hunk=hunk, message="  ")[0], 400)
        self.assertEqual(self.commit(hunk={"start": 1})[0], 400)
        self.assertEqual(self.commit(path="../README", hunk=hunk)[0], 404)
        self.assertEqual(git(self.top, "log", "--format=%s"), "initial")


class DiscardTest(SourceCase):
    """POST /api/p/P/discard: the same hunks as Commit, thrown away in the working tree."""

    def discard(self, **body):
        return self.client.call("/api/p/demo/discard", dict({"path": PATH}, **body))

    def read(self):
        with open(self.file, encoding="utf-8") as handle:
            return handle.read()

    def test_discard_one_hunk_of_two(self):
        body = self.hunks()
        head = git(self.top, "rev-parse", "HEAD")
        status, out, _ = self.discard(hunk=body["hunks"][0], sha=body["sha"])
        self.assertEqual(status, 200, out)
        self.assertEqual(self.read(), helpers.INTRO + "Third.\n")     # the edit gone, the added line kept
        self.assertEqual(out["sha"], self.client.call("/api/p/demo/file?path=" + PATH)[1]["sha"])
        self.assertFalse(out["all"])
        self.assertIn("repo", out)
        after = self.hunks()
        self.assertEqual([h["new"] for h in after["hunks"]], [["Third."]])
        self.assertEqual(after["sha"], out["sha"])
        self.assertEqual(git(self.top, "rev-parse", "HEAD"), head)           # nothing committed or staged
        self.assertEqual(git(self.top, "diff", "--cached", "--name-only"), "")

    def test_discard_file(self):
        status, out, _ = self.discard(all=True, sha=self.hunks()["sha"])
        self.assertEqual(status, 200, out)
        self.assertTrue(out["all"])
        self.assertEqual(self.read(), helpers.INTRO)
        self.assertEqual(self.hunks()["hunks"], [])
        self.assertEqual(git(self.top, "status", "--porcelain"), "")
        status, out, _ = self.discard(all=True, sha=out["sha"])                 # nothing left
        self.assertEqual(status, 409, out)

    def test_refused_when_the_file_changed_on_disk(self):
        body = self.hunks()
        helpers.write(self.file, "% an agent's line\n" + self.edited)
        for request in ({"hunk": body["hunks"][1]}, {"all": True}):
            status, out, _ = self.discard(sha=body["sha"], **request)
            self.assertEqual(status, 409, out)
            self.assertIn("changed on disk", out["error"])
        self.assertEqual(self.read(), "% an agent's line\n" + self.edited)

    def test_refused_when_head_moved_under_the_hunk(self):
        body = self.hunks()
        helpers.write(self.file, helpers.INTRO.replace("First paragraph.", "First, committed."))
        git(self.top, "commit", "-q", "-am", "elsewhere")
        helpers.write(self.file, self.edited)                                    # the same text as shown
        status, out, _ = self.discard(hunk=body["hunks"][0], sha=body["sha"])
        self.assertEqual(status, 409, out)
        self.assertIn("HEAD of", out["error"])
        self.assertEqual(self.read(), self.edited)

    def test_needs_login_sha_and_a_known_file(self):
        body = self.hunks()
        hunk = body["hunks"][0]
        self.assertEqual(Client(self.client.base).call("/api/p/demo/discard",
                                                       {"path": PATH, "sha": body["sha"], "hunk": hunk})[0], 401)
        self.assertEqual(self.discard(hunk=hunk)[0], 400)
        self.assertEqual(self.discard(hunk={"start": 1}, sha=body["sha"])[0], 400)
        self.assertEqual(self.discard(path="../README", hunk=hunk, sha=body["sha"])[0], 404)
        self.assertEqual(self.read(), self.edited)


class ReverseTest(unittest.TestCase):
    def test_reverse_puts_the_base_lines_back(self):
        head, work = "a\nb\nc\nd\n", "a\nnew\nb\nC\n"
        for hunk in diff.hunks(head, work):
            back = diff.apply_hunks(work, head, [diff.reverse(hunk)])
            self.assertEqual(len(diff.hunks(head, back)), 1)
        added, modified = diff.hunks(head, work)
        self.assertEqual(diff.apply_hunks(work, head, [diff.reverse(added)]), "a\nb\nC\n")
        self.assertEqual(diff.apply_hunks(work, head, [diff.reverse(modified)]), "a\nnew\nb\nc\nd\n")


class StaleBaseTest(unittest.TestCase):
    """Published at an older commit; the source moved on (the lines were committed
    there, and a plan-only publish kept the old snapshot): HEAD shows no change."""

    def test_committed_lines_are_not_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            entry = {k: v for k, v in project.items() if k != "id"}
            cfg = helpers.make_config(tmp, {"demo": entry}, data)
            path = os.path.join(top, "tex", PATH)
            helpers.write(path, helpers.INTRO + "Committed later.\n")
            helpers.publish(cfg.project("demo"), data)                # built: old commit + uncommitted line
            git(top, "commit", "-q", "-am", "commit the line")        # the source moves on
            from reviewdesk import bundle
            bundle.publish(cfg.project("demo"), data, plan_only=True)
            srv, base = server.start_in_thread(data, config=cfg)
            try:
                client = Client(base)
                client.login("Ann Lee")
                body = client.call("/api/p/demo/diff?path=" + PATH)[1]
                self.assertEqual(body["hunks"], [])
                self.assertEqual(body["rev"], git(top, "rev-parse", "HEAD"))
                # without a config the server falls back to the build's commit: the line shows
                srv2, base2 = server.start_in_thread(data)
                try:
                    other = Client(base2)
                    other.login("Ann Lee")
                    self.assertEqual(len(other.call("/api/p/demo/diff?path=" + PATH)[1]["hunks"]), 1)
                finally:
                    srv2.shutdown()
                    srv2.server_close()
                # a browser save: marked against the new HEAD; no PDF bar (a bundle without a TeX run has no line marks)
                loaded = client.call("/api/p/demo/file?path=" + PATH)[1]
                self.assertEqual(client.call("/api/p/demo/file", {"path": PATH, "text": "% top\n" + loaded["text"],
                                                                 "base_sha": loaded["sha"]})[0], 200)
                body = client.call("/api/p/demo/diff?path=" + PATH)[1]
                self.assertEqual([(h["kind"], h["start"]) for h in body["hunks"]], [("added", 1)])
                self.assertEqual(body["hunks"][0]["bars"], [])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
