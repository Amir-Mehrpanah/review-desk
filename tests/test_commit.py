"""Commit from the desk into the project's own repository, and HEAD for the diff
gutter meaning that repository's HEAD now (source.py)."""
import os
import tempfile
import unittest

from reviewdesk import diff, server
from tests import helpers
from tests.helpers import Client, git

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
        with self.assertRaises(diff.Mismatch):
            diff.apply_hunks(head, head, [deleted])               # a deletion that is not in the working tree


class CommitEndpointTest(unittest.TestCase):
    """POST /api/p/P/commit and GET .../diff with a config naming a temp repository."""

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

    def test_a_desk_save_is_in_the_working_tree_and_can_be_committed(self):
        _, loaded, _ = self.client.call("/api/p/demo/file?path=" + PATH)
        text = loaded["text"].replace("\\section{Intro}", "\\section{Intro} % saved in the desk")
        status, saved, _ = self.client.call("/api/p/demo/file", {"path": PATH, "text": text, "base_sha": loaded["sha"]})
        self.assertEqual(status, 200, saved)
        hunks = self.hunks()["hunks"]
        mine = [h for h in hunks if "saved in the desk" in "".join(h["new"])]
        self.assertEqual((len(hunks), len(mine)), (3, 1))                 # uncommitted at once, beside the other two
        self.assertEqual(git(self.top, "log", "--format=%s"), "initial")
        status, out, _ = self.commit(hunk=mine[0])
        self.assertEqual(status, 200, out)
        self.assertIn("saved in the desk", git(self.top, "show", "HEAD:tex/" + PATH))
        self.assertEqual(len(self.hunks()["hunks"]), 2)
        with open(self.file) as handle:
            self.assertEqual(handle.read(), text)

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
                # a browser save: marked against the new HEAD, mapped to the published lines for the PDF bars
                loaded = client.call("/api/p/demo/file?path=" + PATH)[1]
                self.assertEqual(client.call("/api/p/demo/file", {"path": PATH, "text": "% top\n" + loaded["text"],
                                                                 "base_sha": loaded["sha"]})[0], 200)
                body = client.call("/api/p/demo/diff?path=" + PATH)[1]
                self.assertEqual([(h["kind"], h["start"]) for h in body["hunks"]], [("added", 1)])
                self.assertEqual(body["line_map"][:3], [0, 0, 1])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
