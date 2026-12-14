import gzip
import json
import time
import os
import tempfile
import unittest
import urllib.error
import urllib.request

from reviewdesk import agent, anchor, bundle, grounding, server, store, synctex
from tests import helpers
from tests.helpers import Client


def record_edit(data, file, old, new, ops):
    """Record an exact edit of `file` in the demo project's journal, as the desk's write paths do."""
    from reviewdesk import anchor, journal
    journal.Journal(data, "demo").append({"file": file, "before": anchor.text_id(old), "after": anchor.text_id(new),
                                          "ops": ops, "by": {"kind": "editor"}, "text": old})


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        cls.cfg = helpers.make_config(cls.tmp.name, {"demo": {k: v for k, v in cls.project.items() if k != "id"}},
                                      cls.data)
        helpers.publish(cls.project, cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data, config=cls.cfg)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def ann(self):
        client = Client(self.base)
        self.assertEqual(client.login("Ann Lee")[0], 200)
        return client

    def test_a_request_logs_method_path_keys_status_bytes_and_duration(self):
        import io, re, urllib.request
        from unittest import mock
        err = io.StringIO()
        with mock.patch.object(self.server.RequestHandlerClass, "quiet", False), mock.patch("sys.stderr", err):
            body = urllib.request.urlopen(self.base + "/?secret=1&b=2").read()
            for _ in range(100):   # the line is written just after the last byte
                if " GET /?b&secret " in err.getvalue():
                    break
                time.sleep(0.02)
        line = [l for l in err.getvalue().splitlines() if " GET /?b&secret " in l]
        self.assertEqual(len(line), 1, err.getvalue())
        self.assertRegex(line[0], r" GET /\?b&secret 200 (\d+) bytes \d+\.\d ms$")
        self.assertGreaterEqual(int(re.search(r"(\d+) bytes", line[0]).group(1)), len(body))   # headers included
        self.assertNotIn("secret=1", line[0])

    def test_a_second_live_with_no_file_change_reads_no_file_contents(self):
        from unittest import mock
        from reviewdesk import source as source_mod
        client = self.ann()
        first = client.call("/api/p/demo/live")[1]
        reads = []
        real = source_mod.Source.read
        def counting(src, path):
            reads.append(path)
            return real(src, path)
        with mock.patch.object(source_mod.Source, "read", counting):
            second = client.call("/api/p/demo/live")[1]
            self.assertEqual(reads, [])
            intro = os.path.join(self.project["latex_root"], "sec", "intro.tex")
            before = open(intro, "rb").read()
            try:
                with open(intro, "ab") as handle:
                    handle.write(b"% live\n")
                third = client.call("/api/p/demo/live")[1]
            finally:
                with open(intro, "wb") as handle:
                    handle.write(before)
        self.assertEqual(second["files_digest"], first["files_digest"])
        self.assertNotEqual(third["files_digest"], first["files_digest"])
        self.assertTrue(reads)   # a changed file is read again

    def test_verdict_needs_a_published_hitl_item_and_takes_the_session_author(self):
        client = self.ann()
        status, body, _ = client.call("/api/p/demo/verdict", {"item": "no-such-item", "verdict": "approve"})
        self.assertEqual(status, 404)
        items = json.load(open(os.path.join(self.data, "bundles", "demo",
                                            open(os.path.join(self.data, "bundles", "demo", "current")).read().strip(), "hitl.json")))["items"]
        if not items:
            self.skipTest("the test project has no hitl items")
        item = items[0]["id"]
        status, thread, _ = client.call("/api/p/demo/verdict", {"item": item, "verdict": "revise", "text": "Shorter.", "author": "Mallory"})
        self.assertEqual(status, 200)
        self.assertEqual((thread["messages"][-1]["author"], thread["messages"][-1]["verdict"]), ("Ann Lee", "revise"))
        self.assertEqual(client.call("/api/p/demo/verdict", {"item": item, "verdict": "revise", "text": ""})[0], 400)
        self.assertEqual(client.call("/api/p/demo/verdict", {"item": item, "verdict": "withdraw"})[0], 200)

    def test_the_page_embeds_what_the_start_fetches_as_the_endpoints_answer_it(self):
        import re
        client = self.ann()
        body = client.call("/")[1].decode()
        got = re.search(r'<script type="application/json" id="boot">(.*?)</script>', body, re.S)
        self.assertTrue(got)
        boot = json.loads(got.group(1))
        self.assertNotIn("labels", boot)   # the label places come per plan node key and open file (labels?keys=&file=)
        self.assertNotIn("status", boot)   # the repo state is in the manifest; the build comes by its own request
        self.assertNotIn("compile", client.call("/api/p/demo/status")[1])
        self.assertIn("build", client.call("/api/p/demo/live")[1])
        self.assertNotIn("hitl", boot)   # an item comes with its places when selected (hitl/item?id=)
        for key, path in (("manifest", "manifest"), ("plan", "plan"),
                          ("plancheck", "plancheck?file="), ("grounding", "grounding")):
            self.assertEqual(boot[key], client.call("/api/p/demo/" + path)[1], key)
        eng = client.call("/api/p/demo/settings")[1]
        self.assertEqual(boot["settings"], {k: eng[k] for k in ("engine", "engines")})   # the model and its list come when the gear opens
        self.assertNotIn("models", boot["settings"])
        self.assertNotIn('id="boot"', Client(self.base).call("/")[1].decode())

    def test_bound_to_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_page_and_static_files_need_no_login(self):
        client = Client(self.base)
        status, body, headers = client.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Review desk", body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(client.call("/static/js/main.js")[0], 200)
        self.assertEqual(client.call("/static/vendor/pdfjs/pdf.min.js")[0], 200)
        for bad in ("/static/../server.py", "/static/%2e%2e/server.py", "/static/js/..%2f..%2fserver.py", "/static/.hidden"):
            self.assertEqual(client.call(bad)[0], 404, bad)

    def test_everything_else_needs_a_session(self):
        client = Client(self.base)
        self.assertEqual(client.call("/api/session")[1], {"user": None})
        for path in ("/api/projects", "/api/p/demo/manifest", "/api/p/demo/pdf", "/api/p/demo/comments",
                     "/api/p/demo/file?path=main.tex", "/api/p/demo/angles"):
            self.assertEqual(client.call(path)[0], 401, path)
        self.assertEqual(client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "n"}, "text": "x"})[0], 401)
        self.assertEqual(client.call("/api/p/demo/file", {"path": "main.tex", "text": "x", "base_sha": ""})[0], 401)
        self.assertEqual(client.login("Claude")[0], 403)
        self.assertEqual(client.login("")[0], 403)
        client.cookie = "rd_session=forged"
        self.assertEqual(client.call("/api/projects")[0], 401)

    def test_login_cookie_and_logout(self):
        client = Client(self.base)
        status, body, headers = client.login("Ann Lee")
        self.assertEqual(body, {"user": {"id": "ann-lee", "name": "Ann Lee"}})
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        self.assertEqual(client.call("/api/projects")[1][0]["id"], "demo")
        old = client.cookie
        client.call("/api/session", {"logout": True})
        client.cookie = old
        self.assertEqual(client.call("/api/projects")[0], 401)
        # an old page that still sends a password logs in all the same
        self.assertEqual(Client(self.base).call("/api/session", {"name": "Ann Lee", "password": "x"})[0], 200)

    def test_comment_author_comes_from_the_session(self):
        client = self.ann()
        status, thread, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "plan", "node": "01-intro"}, "text": "hello", "author": "Mallory"})
        self.assertEqual(status, 200)
        self.assertEqual((thread["author"], thread["messages"][0]["author"]), ("Ann Lee", "Ann Lee"))
        bob = Client(self.base)
        bob.login("Bob")
        status, thread, _ = bob.call("/api/p/demo/comments/{}/reply".format(thread["id"]),
                                     {"text": "@claude please check", "author": "Claude"})
        self.assertEqual([m["author"] for m in thread["messages"]], ["Ann Lee", "Bob"])
        status, thread, _ = bob.call("/api/p/demo/comments/{}/status".format(thread["id"]), {"status": "resolved", "status_by": "Ann"})
        self.assertEqual(thread["status_by"], "Bob")
        queue = store.Store(self.data, "demo").queue()
        self.assertEqual([(e["thread"], e["asked_by"]) for e in queue], [(thread["id"], "Bob")])
        listed = {t["id"]: t for t in bob.call("/api/p/demo/comments")[1]}
        self.assertEqual(listed[thread["id"]]["request"]["state"], "queued")
        store.Store(self.data, "demo").claim(thread["id"], "looking")
        listed = {t["id"]: t for t in bob.call("/api/p/demo/comments")[1]}
        self.assertEqual((listed[thread["id"]]["request"]["state"], listed[thread["id"]]["request"]["note"]), ("working", "looking"))

    def test_a_model_mention_is_queued_with_its_model_and_the_config_adds_models(self):
        client = self.ann()
        status, t, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "plan", "node": "01-intro"}, "text": "@opus is this right?"})
        self.assertEqual(status, 200, t)
        st = store.Store(self.data, "demo")
        self.assertEqual([e.get("model") for e in st.queue() if e["thread"] == t["id"]], ["opus"])
        st.reply(t["id"], store.CLAUDE, "Yes.")   # the class shares one queue: leave it empty
        with tempfile.TemporaryDirectory() as d:
            cfg = helpers.make_config(d, {"x": {"latex_root": ".", "main": "m.tex",
                                                "agent": {"models": {"sonnet": "claude-sonnet-x"}}}})
            self.assertEqual(server.App(d, config=cfg).store("x").models,
                             {"opus": "opus", "fable": "fable", "sonnet": "claude-sonnet-x"})

    def test_settings_keep_each_reviewers_default_model(self):
        client = self.ann()
        # engine: None, a server without a build config (the project's LaTeX engine: test_engine.py)
        self.assertEqual(client.call("/api/p/demo/settings")[1], {"default_model": None, "models": ["fable", "opus"],
                                                                  "engine": None, "engines": ["pdflatex", "xelatex", "lualatex"]})
        status, out, _ = client.call("/api/p/demo/settings", {"default_model": "opus"})
        self.assertEqual((status, out["default_model"]), (200, "opus"))
        self.assertEqual(client.call("/api/p/demo/settings", {"default_model": "gpt"})[0], 400)
        self.assertEqual(client.call("/api/p/demo/settings")[1]["default_model"], "opus")
        self.assertIsNone(store.Store(self.data, "demo").default_model("Bob"))
        client.call("/api/p/demo/settings", {"default_model": "default"})
        self.assertIsNone(client.call("/api/p/demo/settings")[1]["default_model"])

    def test_ask_claude_opens_a_claude_chat_queued_without_a_mention(self):
        client = self.ann()
        status, chat, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "plan", "node": "01-intro"}, "text": "is this right?", "ask_claude": True})
        self.assertEqual(status, 200, chat)
        self.assertTrue(chat["claude_chat"])
        self.assertEqual(chat["messages"][0]["text"], "is this right?")   # the text is not rewritten
        status, normal, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "plan", "node": "01-intro"}, "text": "a plain comment", "ask_claude": "yes"})
        self.assertNotIn("claude_chat", normal)
        st = store.Store(self.data, "demo")
        listed = {t["id"]: t for t in client.call("/api/p/demo/comments")[1]}
        self.assertTrue(listed[chat["id"]]["claude_chat"])
        self.assertEqual(listed[chat["id"]]["request"]["state"], "queued")
        st.reply(chat["id"], store.CLAUDE, "Because.")   # the class shares one queue: leave it empty

    def test_delete_message_only_by_its_author(self):
        client = self.ann()
        _, t, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "one"})
        _, t, _ = client.call("/api/p/demo/comments/{}/reply".format(t["id"]), {"text": "@claude two"})
        two = t["messages"][1]["id"]
        bob = Client(self.base)
        bob.login("Bob")
        status, _, _ = bob.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": two})
        self.assertEqual(status, 403)
        st = store.Store(self.data, "demo")
        st.claim(t["id"], "on it")
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": two})
        self.assertEqual((status, out["error"]), (409, "Claude is already working on it"))
        st.reply(t["id"], store.CLAUDE, "done")   # the class shares one queue: leave it empty
        st.reply(t["id"], store.CLAUDE, "unasked")   # answers no request
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": two})
        self.assertEqual(status, 200)
        self.assertEqual([m["text"] for m in out["messages"]], ["one", "unasked"])   # its answer went with it
        one, unasked = out["messages"][0]["id"], out["messages"][1]["id"]
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": unasked})
        self.assertEqual(status, 403)   # Claude's message is not hers
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": one})
        self.assertEqual(status, 200)
        self.assertEqual(out["status"], "open")   # not the only message: just it goes

    def test_drafts_are_their_authors_only_follow_the_text_and_post_as_comments(self):
        client = self.ann()
        sha = client.call("/api/p/demo/file?path=main.tex")[1]["sha"]
        status, d, _ = client.call("/api/p/demo/comments/drafts", {
            "anchor": {"type": "source", "file": "main.tex", "line": 3, "ch": 0, "quote": "\\input{sec/intro}",
                       "sha": sha, "dirty": False}, "text": "@claude half"})
        self.assertEqual((status, d["status"], d["anchor"]["base"]), (200, "draft", sha), d)
        status, _, _ = client.call("/api/p/demo/comments/drafts", {
            "anchor": {"type": "source", "file": "main.tex", "line": 3, "quote": "x", "sha": sha, "dirty": True}, "text": "x"})
        self.assertEqual(status, 409)   # as a comment: only on the saved file
        st = store.Store(self.data, "demo")
        self.assertFalse([e for e in st.queue() if e["thread"] == d["id"]])
        mine = {t["id"]: t for t in client.call("/api/p/demo/comments")[1]}[d["id"]]
        self.assertEqual((mine["status"], mine["at"]["line"], "mark" in mine), ("draft", 3, False))
        bob = Client(self.base)
        bob.login("Bob")
        self.assertNotIn(d["id"], [t["id"] for t in bob.call("/api/p/demo/comments")[1]])
        for path in ("draft", "submit", "discard"):
            self.assertEqual(bob.call("/api/p/demo/comments/{}/{}".format(d["id"], path), {"text": "x"})[0], 403)
        self.assertEqual(bob.call("/api/p/demo/comments/{}/reply".format(d["id"]), {"text": "x"})[0], 409)
        status, d, _ = client.call("/api/p/demo/comments/{}/draft".format(d["id"]), {"text": "@claude half more"})
        self.assertEqual((status, d["messages"][0]["text"]), (200, "@claude half more"))
        status, t, _ = client.call("/api/p/demo/comments/{}/submit".format(d["id"]), {"text": "@claude all of it"})
        self.assertEqual((status, t["status"], t["id"]), (200, "open", d["id"]))
        late = client.call("/api/p/demo/comments/{}/draft".format(d["id"]), {"text": "@claude half more"})   # sent before the post
        self.assertEqual((late[0], d["id"] in late[1]["error"]), (409, False), late)
        self.assertEqual(client.call("/api/p/demo/comments/{}/discard".format(d["id"]), {})[0], 200)   # a late delete: nothing
        self.assertEqual([e["text"] for e in st.queue() if e["thread"] == t["id"]], ["@claude all of it"])
        self.assertIn(t["id"], [x["id"] for x in bob.call("/api/p/demo/comments")[1]])
        st.reply(t["id"], store.CLAUDE, "Done.")   # the class shares one queue: leave it empty
        _, e, _ = client.call("/api/p/demo/comments/drafts", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "maybe"})
        self.assertEqual(client.call("/api/p/demo/comments/{}/discard".format(e["id"]), {})[0], 200)
        self.assertNotIn(e["id"], [x["id"] for x in client.call("/api/p/demo/comments")[1]])

    def test_a_whole_thread_is_deleted_by_its_only_author(self):
        client = self.ann()
        _, t, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "gone soon"})
        bob = Client(self.base)
        bob.login("Bob")
        self.assertEqual(bob.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"all": True})[0], 403)
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"all": True})
        self.assertEqual((status, out["status"]), (200, "removed"))
        self.assertNotIn(t["id"], [x["id"] for x in client.call("/api/p/demo/comments")[1]])

    def test_what_was_deleted_elsewhere_is_a_409_in_the_users_terms_without_ids(self):
        client = self.ann()
        _, t, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "one"})
        status, out, _ = client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"message": "m-1-abc"})
        self.assertEqual((status, out.get("gone")), (409, True), out)
        self.assertTrue(out["error"].startswith("This message was deleted") and "m-1-abc" not in out["error"], out)
        self.assertEqual(client.call("/api/p/demo/comments/{}/delete".format(t["id"]), {"all": True})[0], 200)
        missing = "c-20260101T000000-abc123"
        for thread in (t["id"], missing):   # deleted in another tab, or not there at all
            for path, body in (("reply", {"text": "two"}), ("status", {"status": "resolved"}),
                               ("delete", {"message": t["messages"][0]["id"]}), ("delete", {"all": True})):
                status, out, _ = client.call("/api/p/demo/comments/{}/{}".format(thread, path), body)
                self.assertEqual((status, out.get("gone")), (409, True), (path, out))
                self.assertEqual(out["error"], "This comment was deleted, perhaps in another tab. "
                                               "Reload the page to see the comments as they are now.")
        unit = "plan:01-intro"
        status, out, _ = client.call("/api/p/demo/angles/{}/choose".format(unit), {"id": "a-1-abc"})
        self.assertEqual((status, out.get("gone"), "a-1-abc" in out["error"]), (409, True, False), out)
        with self.assertRaisesRegex(store.StoreError, "no such thread: " + missing):   # the CLI keeps the id
            store.Store(self.data, "demo").thread(missing)

    def test_stop_ends_the_threads_request_and_a_finished_one_is_a_409(self):
        client = self.ann()
        _, t, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "@claude look"})
        st = store.Store(self.data, "demo")
        st.claim(t["id"], "on it")
        stopped = []
        class Running:                 # the project's agent (agent.AGENTS), with a session for the thread
            def stop(self, thread):
                stopped.append((thread, [e for e in st.queue() if e["thread"] == thread]))
                return True
        agent.AGENTS["demo"] = Running()
        self.addCleanup(agent.AGENTS.pop, "demo", None)
        self.assertEqual(Client(self.base).call("/api/p/demo/comments/{}/stop".format(t["id"]), {})[0], 401)
        bob = Client(self.base)
        bob.login("Bob")
        status, out, _ = bob.call("/api/p/demo/comments/{}/stop".format(t["id"]), {})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["messages"][-1]["text"].split(".")[0], "Stopped by Bob")
        self.assertEqual(stopped, [(t["id"], [])])     # the session is ended once its requests are out of the queue
        self.assertNotIn("request", {x["id"]: x for x in client.call("/api/p/demo/comments")[1]}[t["id"]])
        status, out, _ = bob.call("/api/p/demo/comments/{}/stop".format(t["id"]), {})
        self.assertEqual((status, out["error"]), (409, "Claude's request on this thread has already finished"))
        self.assertEqual(len(stopped), 1)

    def test_a_working_requests_activity_is_its_own_fetch(self):
        client = self.ann()
        _, t, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "01-intro"}, "text": "@claude look"})
        path = "/api/p/demo/comments/{}/activity".format(t["id"])
        self.assertEqual(client.call(path)[1], [])        # queued: no steps
        st = store.Store(self.data, "demo")
        asked = [e["message"] for e in st.claim(t["id"])]
        st.step(t["id"], asked, "List the files")
        st.step(t["id"], asked, "Workflow loop started")
        status, out, _ = client.call(path)
        self.assertEqual(status, 200)
        self.assertEqual([s["text"] for s in out], ["List the files", "Workflow loop started"])
        request = {x["id"]: x for x in client.call("/api/p/demo/comments")[1]}[t["id"]]["request"]
        self.assertEqual(request["step"], "Workflow loop started")
        self.assertNotIn("activity", request)             # the comments poll does not carry the list
        self.assertEqual(Client(self.base).call(path)[0], 401)
        st.reply(t["id"], store.CLAUDE, "done")            # answered: out of the queue (the store is shared)
        self.assertEqual(client.call(path)[1], [])

    def test_source_comment_is_anchored_from_the_saved_file(self):
        client = self.ann()
        sha = client.call("/api/p/demo/file?path=main.tex")[1]["sha"]
        status, thread, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "source", "file": "main.tex", "line": 3, "ch": 0, "quote": "\\input{sec/intro}",
                       "before": "forged", "sha": sha, "dirty": False},
            "text": "why input?"})
        self.assertEqual(status, 200, thread)
        a = thread["anchor"]
        self.assertEqual((a["line"], a["quote"], a["base"], a["end"] - a["start"]), (3, "\\input{sec/intro}", sha, 17))
        self.assertTrue(a["before"].endswith("\\begin{document}\n"))
        status, _, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "source", "file": "../../x", "line": 1}, "text": "x"})
        self.assertEqual(status, 404)
        listed = [t for t in client.call("/api/p/demo/comments")[1] if t["id"] == thread["id"]][0]
        self.assertEqual(listed["at"], {"line": 3, "ch": 0, "end_line": 3, "end_ch": 17, "status": "exact"})

    def test_source_comment_gets_the_build_mark_made_for_its_range(self):
        client = self.ann()
        sha = client.call("/api/p/demo/file?path=main.tex")[1]["sha"]
        _, thread, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "source", "file": "main.tex", "line": 3, "ch": 0, "quote": "\\input{sec/intro}",
                       "sha": sha, "dirty": False}, "text": "a mark?"})
        a = thread["anchor"]
        bundle_dir = os.path.join(self.data, "bundles", "demo",
                                  open(os.path.join(self.data, "bundles", "demo", "current")).read().strip())
        path = os.path.join(bundle_dir, "commentmarks.json")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        mark = {"file": "main.tex", "line": 3, "base": a["base"], "start": a["start"], "end": a["end"], "page": 1, "x": 72.0, "y": 700.5,
                "up": 8.4, "down": 3.6}
        for made, want in ((mark, {"page": 1, "x": 72.0, "y": 700.5, "up": 8.4, "down": 3.6}), (dict(mark, start=a["start"] + 1), None),
                           (dict(mark, base="0" * 40), None)):
            with open(path, "w") as handle:
                json.dump({"version": 1, "marks": {thread["id"]: made}, "skipped": []}, handle)
            listed = [t for t in client.call("/api/p/demo/comments")[1] if t["id"] == thread["id"]][0]
            self.assertEqual(listed.get("mark"), want)

    def test_a_selection_in_the_pdf_comments_on_its_source_words(self):
        import gzip
        client = self.ann()
        bundle_dir = os.path.join(self.data, "bundles", "demo",
                                  open(os.path.join(self.data, "bundles", "demo", "current")).read().strip())
        with open(os.path.join(bundle_dir, "source", "main.tex")) as handle:
            text = handle.read()
        start = text.index("\\input{sec/intro}")
        words = {"version": 1, "files": [{"file": "main.tex", "base": anchor.text_id(text)}],
                 "words": [[0, start, start + 17]], "marks": [[0, 1, 72.0, 700.0, 8.0, 3.0], [1, 1, 120.0, 700.0, 8.0, 3.0]]}
        path = os.path.join(bundle_dir, "wordmarks.json.gz")
        with gzip.open(path, "wt") as handle:
            json.dump(words, handle)
        self.addCleanup(os.remove, path)
        status, got, _ = client.call("/api/p/demo/pdfwords", {"from": {"page": 1, "x": 80, "y": 702}, "to": {"page": 1, "x": 80, "y": 702}})
        self.assertEqual(status, 200, got)
        self.assertEqual((got["file"], got["line"], got["quote"], got["start"]), ("main.tex", 3, "\\input{sec/intro}", start))
        status, err, _ = client.call("/api/p/demo/pdfwords", {"from": {"page": 1, "x": 80, "y": 500}, "to": {"page": 1, "x": 80, "y": 500}})
        self.assertEqual(status, 409)
        status, thread, _ = client.call("/api/p/demo/comments", {"anchor": {
            "type": "source", "file": "main.tex", "base": got["base"], "start": got["start"], "end": got["end"]}, "text": "from the PDF"})
        self.assertEqual(status, 200, thread)
        self.assertEqual((thread["anchor"]["quote"], thread["anchor"]["start"]), ("\\input{sec/intro}", start))
        status, _, _ = client.call("/api/p/demo/comments", {"anchor": {
            "type": "source", "file": "main.tex", "base": "0" * 40, "start": 1, "end": 2}, "text": "stale"})
        self.assertEqual(status, 409)
        status, _, _ = client.call("/api/p/demo/comments", {"anchor": {"type": "pdf", "page": 1, "x": 1, "y": 1}, "text": "a spot"})
        self.assertEqual(status, 400)   # no new comments on a PDF spot

    def test_source_comment_from_a_stale_editor_copy_is_refused(self):
        client = self.ann()
        sha = client.call("/api/p/demo/file?path=main.tex")[1]["sha"]
        base = {"type": "source", "file": "main.tex", "line": 3, "ch": 0, "quote": "\\input{sec/intro}"}
        for anchor in (dict(base, sha="0" * 40, dirty=False),   # the editor loaded another version
                       dict(base, sha=sha, dirty=True),         # it has unsaved edits
                       dict(base),                              # it does not say which version
                       dict(base, sha=sha, dirty=False, ch=2)):  # the quote is not at that place
            status, body, _ = client.call("/api/p/demo/comments", {"anchor": anchor, "text": "x"})
            self.assertEqual(status, 409, anchor)
            self.assertIn("main.tex", body["error"])

    def test_save_writes_the_working_tree_and_comments_follow_the_text(self):
        client = self.ann()
        path = os.path.join(self.top, "tex", "sec", "intro.tex")
        _, loaded, _ = client.call("/api/p/demo/file?path=sec/intro.tex")
        _, thread, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "source", "file": "sec/intro.tex", "line": 5, "ch": 0, "quote": "Second paragraph.",
                       "sha": loaded["sha"], "dirty": False}, "text": "tighten"})
        self.assertTrue(loaded["same_as_published"])
        new_text = "% a new first line\n" + loaded["text"]
        status, saved, _ = client.call("/api/p/demo/file", {"path": "sec/intro.tex", "text": new_text,
                                                            "base_sha": loaded["sha"], "author": "Mallory",
                                                            "steps": [[[0, 0, "% a new first line\n"]]]})
        self.assertEqual(status, 200, saved)
        self.assertTrue(saved["changed"])
        self.assertEqual(saved["repo"]["changed"], ["sec/intro.tex"])
        # the page learns that the PDF is now older than the source
        self.assertEqual(client.call("/api/p/demo/status")[1]["repo"]["changed"], ["sec/intro.tex"])
        _, again, _ = client.call("/api/p/demo/file?path=sec/intro.tex")
        self.assertFalse(again["same_as_published"])
        self.assertEqual((again["text"], again["sha"]), (new_text, saved["sha"]))
        self.assertEqual(again["line_map"][:4], [0, 0, 1, 2])
        # the diff gutter shows the save against HEAD at once
        self.assertEqual([(h["kind"], h["start"]) for h in client.call("/api/p/demo/diff?path=sec/intro.tex")[1]["hunks"]],
                         [("added", 1)])
        # the comment moved down one line with its text (Save does not journal its edit yet: recorded here)
        record_edit(self.data, "sec/intro.tex", loaded["text"], new_text, [[0, 0, "% a new first line\n"]])
        listed = [t for t in client.call("/api/p/demo/comments")[1] if t["id"] == thread["id"]][0]
        self.assertEqual(listed["at"], {"line": 6, "ch": 0, "end_line": 6, "end_ch": 17, "status": "moved"})
        self.assertEqual((listed["anchor"]["base"], listed["anchor"]["line"]), (saved["sha"], 6))   # rebased on the save
        # a second save from the stale base is refused
        status, body, _ = client.call("/api/p/demo/file", {"path": "sec/intro.tex", "text": "x", "base_sha": loaded["sha"]})
        self.assertEqual(status, 409)
        # so is a save over a change made on disk since loading (VS Code, Claude)
        helpers.write(path, new_text + "from VS Code\n")
        status, body, _ = client.call("/api/p/demo/file", {"path": "sec/intro.tex", "text": "x", "base_sha": saved["sha"]})
        self.assertEqual(status, 409, body)
        with open(path) as handle:
            self.assertEqual(handle.read(), new_text + "from VS Code\n")
        self.assertTrue(client.call("/api/p/demo/file?path=sec/intro.tex")[1]["text"].endswith("from VS Code\n"))
        helpers.write(path, helpers.INTRO)

    def test_a_comment_stays_on_its_text_when_that_is_edited_on_disk_and_goes_when_deleted(self):
        client = self.ann()
        path = os.path.join(self.top, "tex", "sec", "intro.tex")
        _, loaded, _ = client.call("/api/p/demo/file?path=sec/intro.tex")
        line = loaded["text"].split("\n").index("Second paragraph.") + 1
        _, thread, _ = client.call("/api/p/demo/comments", {
            "anchor": {"type": "source", "file": "sec/intro.tex", "line": line, "ch": 0, "quote": "Second paragraph.",
                       "sha": loaded["sha"], "dirty": False}, "text": "stays on its text"})
        try:
            # an agent edits the text and the same words are higher up: the comment stays on its own text
            edited = "Second paragraph.\n" + loaded["text"].replace("Second paragraph.", "Second part.")
            helpers.write(path, edited)
            at0 = loaded["text"].index("Second paragraph.")
            record_edit(self.data, "sec/intro.tex", loaded["text"], edited,
                        [[0, 0, "Second paragraph.\n"], [at0, len("Second paragraph."), "Second part."]])
            listed = {t["id"]: t for t in client.call("/api/p/demo/comments")[1]}
            at = listed[thread["id"]]["at"]
            self.assertEqual((at["line"], at["ch"], at["end_ch"], at["status"]), (line + 1, 0, len("Second part."), "moved"))
            gone = edited.replace("Second part.", "")
            helpers.write(path, gone)
            record_edit(self.data, "sec/intro.tex", edited, gone, [[len("Second paragraph.\n") + at0, len("Second part."), ""]])
            listed = [t["id"] for t in client.call("/api/p/demo/comments")[1]]
            self.assertNotIn(thread["id"], listed)
            kept = store.Store(self.data, "demo").thread(thread["id"])
            self.assertEqual((kept["status"], kept["removed_reason"]), ("removed", "its text was deleted"))
        finally:
            helpers.write(path, helpers.INTRO)

    def test_without_a_config_the_desk_cannot_save(self):
        bare, base = server.start_in_thread(self.data)
        try:
            client = Client(base)
            client.login("Ann Lee")
            _, loaded, _ = client.call("/api/p/demo/file?path=main.tex")
            status, body, _ = client.call("/api/p/demo/file", {"path": "main.tex", "text": "x", "base_sha": loaded["sha"]})
            self.assertEqual(status, 400, body)
            self.assertFalse(client.call("/api/p/demo/status")[1]["repo"]["can_save"])
        finally:
            bare.shutdown()
            bare.server_close()
        with open(os.path.join(self.top, "tex", "main.tex")) as handle:
            self.assertNotEqual(handle.read(), "x")

    def test_only_listed_source_files_can_be_read_or_written(self):
        client = self.ann()
        for path in ("figure.png", "../README", "/etc/passwd", "sec/../../README", ".git/config", ""):
            self.assertEqual(client.call("/api/p/demo/file?path=" + urllib.request.quote(path, safe=""))[0], 404, path)
            self.assertEqual(client.call("/api/p/demo/file", {"path": path, "text": "x", "base_sha": ""})[0], 404, path)
        self.assertEqual(client.call("/api/p/nope/manifest")[0], 404)
        self.assertEqual(client.call("/api/p/..%2f..%2fdata/manifest")[0], 404)

    def test_pdf_is_served_in_ranges(self):
        client = self.ann()
        status, body, headers = client.call("/api/p/demo/pdf")
        size = len(body)
        self.assertEqual((status, headers["Accept-Ranges"], body[:8]), (200, "bytes", b"%PDF-1.4"))
        status, part, headers = client.call("/api/p/demo/pdf", headers={"Range": "bytes=9-18"})
        self.assertEqual((status, part, headers["Content-Range"]), (206, b"0123456789", "bytes 9-18/{}".format(size)))
        status, part, _ = client.call("/api/p/demo/pdf", headers={"Range": "bytes=-6"})
        self.assertEqual((status, part), (206, b"%%EOF\n"))
        self.assertEqual(client.call("/api/p/demo/pdf", headers={"Range": "bytes={}-".format(size + 5)})[0], 416)

    def test_other_hosts_and_origins_are_refused(self):
        client = self.ann()
        self.assertEqual(client.call("/api/projects", headers={"Host": "evil.example:80"})[0], 403)
        self.assertEqual(client.call("/", headers={"Host": "10.0.0.5:8765"})[0], 403)
        body = {"anchor": {"type": "plan", "node": "n"}, "text": "x"}
        self.assertEqual(client.call("/api/p/demo/comments", body, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(client.call("/api/p/demo/comments", body, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        request = urllib.request.Request(self.base + "/api/p/demo/comments", data=json.dumps(body).encode(),
                                         headers={"Cookie": client.cookie, "Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 415)
        caught.exception.close()

    def test_angles_record_who_chose(self):
        client = self.ann()
        unit = "plan:01-intro"
        store.Store(self.data, "demo").propose_angle(unit, store.CLAUDE, "Lead with the example")
        _, record, _ = client.call("/api/p/demo/angles/{}/propose".format(unit), {"statement": "Lead with the theorem", "author": "X"})
        self.assertEqual([p["author"] for p in record["proposals"]], ["Claude", "Ann Lee"])
        _, record, _ = client.call("/api/p/demo/angles/{}/choose".format(unit), {"id": record["proposals"][0]["id"], "author": "X"})
        self.assertEqual(record["choice"]["author"], "Ann Lee")
        _, record, _ = client.call("/api/p/demo/angles/{}/edit".format(unit),
                                   {"id": record["proposals"][1]["id"], "statement": "Lead with the main theorem"})
        self.assertEqual(record["proposals"][1]["edited_by"], "Ann Lee")
        self.assertEqual(list(client.call("/api/p/demo/angles")[1]), [unit])

    def test_plan_and_hitl_are_served(self):
        client = self.ann()
        plan = client.call("/api/p/demo/plan")[1]
        self.assertEqual(plan["nodes"]["01-intro"]["source"], {"file": "sec/intro.tex", "label": "sec:intro", "line": 2,
                                                              "how": "label"})
        self.assertEqual(client.call("/api/p/demo/hitl")[1]["items"][0]["refs"], [{"file": "sec/intro.tex", "lines": [[3, 3]]}])
        item = client.call("/api/p/demo/hitl")[1]["items"][0]
        self.assertEqual(client.call("/api/p/demo/hitl/item?id=" + item["id"])[1], item)
        self.assertEqual(client.call("/api/p/demo/hitl/item?id=nope")[0], 404)
        self.assertEqual(client.call("/api/p/demo/synctex")[1]["pages"], [])


class PageAsksTest(helpers.ServerMixin, unittest.TestCase):
    """The page applies no rule of its own: it asks the server (grounding/unsaved for the
    editor's unsaved text, synctex/lines and synctex/inverse for SyncTeX lookups)."""

    def setUp(self):
        self.tmp = self.case_dir()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        cfg = helpers.make_config(self.tmp.name, {"demo": {k: v for k, v in self.project.items() if k != "id"}}, self.data)
        helpers.publish(self.project, self.data)
        self.serve(self.data, cfg)

    def test_unsaved_text_gets_the_servers_icon_states(self):
        text = "First~\\cite{knuth84,todo-a} words.\n% \\cite{off}\nSecond \\citet{zz}.\n"
        marks = [{"key": "knuth84", "key_index": 0, "cite": ["\\cite{knuth84}", "\\cite{knuth84,todo-a}"],
                  "claims": [["First words.", "First  words."]]},
                 {"key": "old", "key_index": 0, "cite": ["\\citet{old}", "\\citet{zz}"], "claims": []},
                 {"key": "k", "key_index": 0, "cite": ["\\cite{k}", "\\cite{todo}"], "claims": []},
                 {"key": "c", "key_index": 0, "cite": ["\\cite{c}", "\\cite{c}"], "claims": [["Old claim.", "New claim."]]}]
        body = {"path": "sec/intro.tex", "text": text, "marks": marks}
        status, out, _ = self.client.call("/api/p/demo/grounding/unsaved", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(out, grounding.unsaved("sec/intro.tex", text, marks))   # the same function as for the disk
        self.assertEqual([(m["state"], m["key"], m["previous"]) for m in out["marks"]],
                         [(None, "knuth84", False), ("unchecked", "zz", False), ("placeholder", "todo", False),
                          ("unchecked", "c", True)])
        self.assertEqual([(c["line"], c["from"], c["ch"], c["key_index"], c["key"], c["state"]) for c in out["cites"]],
                         [(1, 6, 27, 0, "knuth84", "unchecked"), (1, 6, 27, 1, "todo-a", "placeholder"),
                          (3, 7, 17, 0, "zz", "unchecked")])
        self.assertEqual(self.client.call("/api/p/demo/grounding/unsaved", dict(body, path="nope.tex"))[0], 404)
        self.assertEqual(self.client.call("/api/p/demo/grounding/unsaved", dict(body, text=None))[0], 400)
        self.assertEqual(self.client.call("/api/p/demo/grounding/unsaved", dict(body, marks=[{"key": "x"}]))[0], 400)
        self.assertEqual(Client(self.base).call("/api/p/demo/grounding/unsaved", body)[0], 401)

    def test_synctex_lookups_are_the_servers(self):
        directory, _ = bundle.current_bundle(self.data, "demo")
        data = synctex.parse(os.path.join(os.path.dirname(__file__), "fixtures", "sample.synctex"))
        with gzip.open(os.path.join(directory, "synctex.json.gz"), "wt") as handle:
            json.dump(data, handle)
        index = synctex.Index(data)
        status, raw, headers = self.client.call("/api/p/demo/synctex/lines")
        self.assertEqual((status, headers["Content-Encoding"]), (200, "gzip"))
        lines = json.loads(gzip.decompress(raw))["lines"]
        self.assertEqual(lines, json.loads(json.dumps(index.lines())))
        names = json.loads(gzip.decompress(self.client.call("/api/p/demo/synctex/lines?names=1")[1]))
        self.assertEqual(names["files"], sorted(index.lines()))
        one = json.loads(gzip.decompress(self.client.call("/api/p/demo/synctex/lines?file=sec/a.tex")[1]))
        self.assertEqual(one["lines"], json.loads(json.dumps({"sec/a.tex": index.lines()["sec/a.tex"]})))
        page = json.loads(gzip.decompress(self.client.call("/api/p/demo/synctex/lines?pages=1")[1]))
        self.assertEqual(page["left"]["1"] > 0, True)
        self.assertEqual(self.client.call("/api/p/demo/synctex/lines?pages=x")[0], 400)
        hit = self.client.call("/api/p/demo/synctex/inverse?page=1&x=73&y=95")[1]
        self.assertEqual(hit, {"hit": {"file": "sec/a.tex", "line": 3}})
        self.assertEqual(self.client.call("/api/p/demo/synctex/inverse?page=1&x=100&y=300")[1], {"hit": None})
        self.assertEqual(self.client.call("/api/p/demo/synctex/inverse?page=1")[0], 400)
        self.assertEqual(Client(self.base).call("/api/p/demo/synctex/lines")[0], 401)


class LiveGroundingTest(helpers.ServerMixin, unittest.TestCase):
    """The grounding records are read live from <project root>/cited_papers/grounding.json:
    a grounding run shows without a republish; /live tells the page when to reload them."""

    def setUp(self):
        self.tmp = self.case_dir()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        cfg = helpers.make_config(self.tmp.name, {"demo": {k: v for k, v in self.project.items() if k != "id"}}, self.data)
        helpers.publish(self.project, self.data)
        self.serve(self.data, cfg)
        self.path = os.path.join(self.top, "cited_papers", "grounding.json")

    def write(self, verdict, size_pad=""):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        record = {"id": "r1", "file": "tex/sec/intro.tex", "line": 5, "key": "k", "anchor": "Second paragraph.",
                  "claim": "Second paragraph.", "verdict": verdict, "explanation": "x" + size_pad}
        with open(self.path, "w") as handle:
            json.dump({"version": 1, "papers": {}, "citations": [record]}, handle)

    def test_records_appear_and_change_without_a_republish(self):
        status, none, _ = self.client.call("/api/p/demo/grounding")
        self.assertEqual((status, none["citations"]), (200, []))
        live0 = self.client.call("/api/p/demo/live")[1]
        self.assertEqual(live0["grounding"], none["stamp"])
        self.write("grounded")
        live1 = self.client.call("/api/p/demo/live")[1]
        self.assertNotEqual(live1["grounding"], live0["grounding"])
        data = self.client.call("/api/p/demo/grounding")[1]
        self.assertEqual(data["stamp"], live1["grounding"])
        c = data["citations"][0]
        for gone in ("claim", "quote", "explanation", "anchor", "checked"):
            self.assertNotIn(gone, c)
        card = self.client.call("/api/p/demo/ui/grounding?id=r1")[1]
        self.assertIn(b"<b>Claim: </b>Second paragraph.", card)
        # the fixture's anchor holds no \cite of the key: no place (grounding.find_cite, rule c)
        self.assertEqual((c["file"], c["line"], c["verdict"], c["anchor_status"], c["stale"]),
                         ("sec/intro.tex", None, "grounded", "no cite in anchor", True))
        self.assertEqual(self.client.call("/api/p/demo/live")[1], live1)     # unchanged file: same stamp
        self.write("partial", "longer")
        data = self.client.call("/api/p/demo/grounding")[1]
        self.assertNotEqual(data["stamp"], live1["grounding"])
        self.assertEqual(data["citations"][0]["verdict"], "partial")

    def test_live_reports_each_source_file_as_it_is_on_disk(self):
        """/live carries the working tree's blob id of each open file, the same id
        /file reports: the page refetches an open file an agent changed on disk."""
        live0 = self.client.call("/api/p/demo/live?open=main.tex,sec/intro.tex")[1]
        opened = self.client.call("/api/p/demo/file?path=sec/intro.tex")[1]
        self.assertEqual(set(live0["files"]), {"main.tex", "sec/intro.tex"})
        self.assertEqual(live0["files"]["sec/intro.tex"], opened["sha"])
        with open(os.path.join(self.project["latex_root"], "sec", "intro.tex"), "a") as handle:
            handle.write("Written by an agent.\n")
        live1 = self.client.call("/api/p/demo/live?open=main.tex,sec/intro.tex")[1]
        now = self.client.call("/api/p/demo/file?path=sec/intro.tex")[1]
        self.assertNotEqual(live1["files"]["sec/intro.tex"], opened["sha"])
        self.assertEqual(live1["files"]["sec/intro.tex"], now["sha"])
        self.assertTrue(now["text"].endswith("Written by an agent.\n"))
        self.assertEqual(live1["files"]["main.tex"], live0["files"]["main.tex"])
        self.assertNotEqual(live1["files_digest"], live0["files_digest"])
        self.assertEqual(self.client.call("/api/p/demo/live")[1]["files"], {})   # none open: no ids, only the digest

    def test_the_editor_place_is_in_the_file_on_disk(self):
        """The PDF's side is placed in the bundle's sources, the editor's in the file as it
        is on disk now, each by the same exact rules; a change on disk changes the stamp."""
        self.write("grounded")
        before = self.client.call("/api/p/demo/grounding")[1]
        self.assertEqual(before["citations"][0]["editor"]["rule"], "c")
        self.assertEqual(before["citations"][0]["editor"]["stale_reason"], "the citation is not in the file on disk")
        self.assertIn(b"The citation is no longer in the file: neither in the build&#x27;s source nor on disk",
                      self.client.call("/api/p/demo/ui/grounding?id=r1")[1])
        intro = os.path.join(self.project["latex_root"], "sec", "intro.tex")
        with open(intro, "w") as handle:
            handle.write(helpers.INTRO.replace("Second paragraph.", "Second paragraph~\\cite{k}."))
        live = self.client.call("/api/p/demo/live?open=sec/intro.tex")[1]
        data = self.client.call("/api/p/demo/grounding")[1]
        self.assertNotEqual(live["grounding"], before["stamp"])
        self.assertEqual(data["stamp"], live["grounding"])
        c = data["citations"][0]
        self.assertEqual((c["rule"], c["line"]), ("c", None))   # the PDF's sources: no \cite of k
        self.assertIn(b"Not in the current PDF: it was built before this citation was added. Rebuild to place it.",
                      self.client.call("/api/p/demo/ui/grounding?id=r1")[1])   # placed on disk, not in the build's source
        self.assertEqual(c["editor"], {"sha": live["files"]["sec/intro.tex"], "rule": "b", "line": 5,
                                       "from": len("Second paragraph~"), "ch": len("Second paragraph~\\cite{k}"),
                                       "key_index": 0, "claim_spans": [], "stale": True,
                                       "stale_reason": "the sentence changed since the check"})
        with open(intro, "w") as handle:
            handle.write(helpers.INTRO + "Third~\\cite{k}.\n\nFourth~\\cite{k}.\n")
        c = self.client.call("/api/p/demo/grounding")[1]["citations"][0]
        self.assertEqual((c["editor"]["rule"], c["editor"]["line"], c["editor"]["ch"]), ("c", None, None))
        self.assertEqual(c["editor"]["stale_reason"], "the key is cited 2 times in the file on disk; the record cannot be placed")
        self.assertNotIn("stale_reason", c)   # the card's, not the icon's
        status, card, headers = self.client.call("/api/p/demo/ui/grounding?id=r1")
        self.assertEqual(status, 200)
        self.assertIn(b"The citation is not in the build", card)
        self.assertEqual(self.client.call("/api/p/demo/ui/grounding?id=r1", headers={"If-None-Match": headers["ETag"]})[0], 304)
        self.assertEqual(self.client.call("/api/p/demo/ui/grounding?id=nope")[0], 404)

    def test_redo_opens_one_claude_chat_on_the_exact_cite(self):
        """Redo check: a Claude chat anchored on exactly the record's \\cite in the file on
        disk, with one queued request; a second redo while it is pending queues nothing."""
        intro = os.path.join(self.project["latex_root"], "sec", "intro.tex")
        text = helpers.INTRO.replace("Second paragraph.", "A made-up claim about owls~\\cite{a,k} and more.")
        with open(intro, "w") as handle:
            handle.write(text)
        self.write("grounded")
        c = self.client.call("/api/p/demo/grounding")[1]["citations"][0]
        self.assertEqual(c["editor"]["line"], 5)
        status, out, _ = self.client.call("/api/p/demo/grounding/redo", {"id": "r1", "sha": c["editor"]["sha"]})
        self.assertEqual((status, out["created"]), (200, True))
        t = out["thread"]
        start = text.index("\\cite{a,k}")
        self.assertEqual((t["claude_chat"], t["grounding"], t["author"]), (True, "r1", "Ann Lee"))
        self.assertEqual((t["anchor"]["file"], t["anchor"]["line"], t["anchor"]["start"], t["anchor"]["end"], t["anchor"]["quote"]),
                         ("sec/intro.tex", 5, start, start + len("\\cite{a,k}"), "\\cite{a,k}"))
        self.assertIn("Redo the grounding check of \\cite{k} here (record r1)", t["messages"][0]["text"])
        st = store.Store(self.data, "demo")
        self.assertEqual([q["thread"] for q in st.queue()], [t["id"]])
        status, again, _ = self.client.call("/api/p/demo/grounding/redo", {"id": "r1", "sha": c["editor"]["sha"]})
        self.assertEqual((status, again["created"], again["thread"]["id"]), (200, False, t["id"]))
        self.assertEqual(len(st.queue()), 1)
        self.assertEqual(len(st.threads()), 1)
        # a file changed since the page placed the record: 409, nothing queued
        self.assertEqual(self.client.call("/api/p/demo/grounding/redo", {"id": "r1", "sha": "0" * 40})[0], 409)
        st.reply(t["id"], store.CLAUDE, "Grounded again.")   # answered: a new redo opens a new chat
        status, third, _ = self.client.call("/api/p/demo/grounding/redo", {"id": "r1", "sha": c["editor"]["sha"]})
        self.assertEqual((status, third["created"]), (200, True))
        self.assertNotEqual(third["thread"]["id"], t["id"])

    def test_an_unchecked_cite_is_listed_and_ground_anchors_on_it_once(self):
        """A \\cite without a record: listed as not checked (the PDF's side from the
        bundle, the editor's from the file on disk); "Ground this citation" makes one
        Claude chat on exactly that \\cite; a placeholder asks for suggestions."""
        intro = os.path.join(self.project["latex_root"], "sec", "intro.tex")
        text = helpers.INTRO.replace("Second paragraph.", "Owls~\\cite{zz} fly, and \\citep[p.~2]{todo-x,k} too.")
        with open(intro, "w") as handle:
            handle.write(text)
        data = self.client.call("/api/p/demo/grounding")[1]
        self.assertEqual(data["unchecked"], {})   # the page carries none: they come per file / page
        self.assertEqual(self.client.call("/api/p/demo/grounding/marks?pages=1,2")[1]["files"], [])   # the bundle's text has no \cite
        marks = self.client.call("/api/p/demo/grounding/marks?file=sec/intro.tex")[1]["files"]
        self.assertEqual(len(marks), 1)
        ed = marks[0]["items"]
        self.assertEqual([(i["key"], i["state"], i["line"], i["nth"]) for i in ed],
                         [("zz", "unchecked", 5, 0), ("todo-x", "placeholder", 5, 1), ("k", "unchecked", 5, 1)])
        zz = ed[0]
        body = {"file": marks[0]["file"], "line": zz["line"], "nth": zz["nth"], "key": "zz", "sha": marks[0]["sha"]}
        status, out, _ = self.client.call("/api/p/demo/grounding/redo", body)
        self.assertEqual((status, out["created"]), (200, True), out)
        t = out["thread"]
        start = text.index("\\cite{zz}")
        self.assertEqual((t["claude_chat"], t["grounding"], t["author"]), (True, "sec/intro.tex:5:0:zz", "Ann Lee"))
        self.assertEqual((t["anchor"]["line"], t["anchor"]["start"], t["anchor"]["end"], t["anchor"]["quote"]),
                         (5, start, start + len("\\cite{zz}"), "\\cite{zz}"))
        self.assertEqual(t["messages"][0]["text"], "Ground \\cite{zz} here: check it against the sentence as it reads "
                                                   "now, with the citation-grounding skill.")
        st = store.Store(self.data, "demo")
        again = self.client.call("/api/p/demo/grounding/redo", body)[1]
        self.assertEqual((again["created"], again["thread"]["id"], len(st.queue())), (False, t["id"], 1))
        # the placeholder: suggestions first, on the whole \citep
        ph = ed[1]
        status, out, _ = self.client.call("/api/p/demo/grounding/redo", {"file": marks[0]["file"], "line": 5, "nth": 1,
                                                                          "key": "todo-x", "sha": marks[0]["sha"]})
        self.assertEqual((status, out["thread"]["anchor"]["quote"]), (200, "\\citep[p.~2]{todo-x,k}"))
        self.assertTrue(out["thread"]["messages"][0]["text"].startswith("Suggest citations for this sentence"))
        self.assertEqual(len(st.queue()), 2)
        # claimed, then answered: the chat lists no request any more (the page shows nothing
        # in progress) and its done entry has its final state, not "working"
        suggest = out["thread"]["id"]
        st.claim(suggest, "finding candidates")
        listed = {x["id"]: x for x in self.client.call("/api/p/demo/comments")[1]}
        self.assertEqual(listed[suggest]["request"]["state"], "working")
        st.reply(suggest, store.CLAUDE, "Three candidates: a, b, c.")
        listed = {x["id"]: x for x in self.client.call("/api/p/demo/comments")[1]}
        self.assertNotIn("request", listed[suggest])
        self.assertEqual([e["state"] for e in st.queue("done") if e["thread"] == suggest], ["answered"])
        self.assertEqual(len(st.queue()), 1)
        # another text than the one it was found in, or no such \cite: 409, nothing queued
        self.assertEqual(self.client.call("/api/p/demo/grounding/redo", dict(body, sha="0" * 40))[0], 409)
        self.assertEqual(self.client.call("/api/p/demo/grounding/redo", dict(body, nth=1))[0], 409)
        self.assertEqual(len(st.queue()), 1)

    def test_redo_of_a_record_with_no_place_is_refused(self):
        self.write("grounded")   # the fixture's anchor holds no \cite of the key: rule c
        c = self.client.call("/api/p/demo/grounding")[1]["citations"][0]
        status, out, _ = self.client.call("/api/p/demo/grounding/redo", {"id": "r1", "sha": c["editor"]["sha"]})
        self.assertEqual(status, 409, out)
        self.assertEqual(store.Store(self.data, "demo").queue(), [])
        self.assertEqual(self.client.call("/api/p/demo/grounding/redo", {"id": "nope"})[0], 404)

    def test_a_half_written_file_keeps_the_last_records(self):
        self.write("grounded")
        good = self.client.call("/api/p/demo/grounding")[1]
        with open(self.path, "w") as handle:
            handle.write('{"version": 1, "citations": [')
        self.assertEqual(self.client.call("/api/p/demo/grounding")[1], good)


if __name__ == "__main__":
    unittest.main()
