"""The comments pane rendered on the server (server.py ui, index; render.py), the
gzipped responses and the bundled assets (assets.py)."""
import gzip
import json
import os
import re
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from reviewdesk import assets, server, store
from tests import helpers
from tests.helpers import Client


def threads_json(html):
    return json.loads(re.search(r'id="threads-json"[^>]*>(.*?)</script>', html, re.S).group(1))


class Forms(Client):
    """A Client that also posts forms, as htmx does."""

    def form(self, path, fields, headers=None):
        import urllib.error
        import urllib.request
        request = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(fields).encode(), method="POST")
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        request.add_header("HX-Request", "true")
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, response.read().decode("utf-8"), response.headers

    def html(self, path, headers=None):
        status, body, h = self.call(path, headers=headers)
        return status, body.decode("utf-8") if isinstance(body, bytes) else body, h


class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        cls.cfg = helpers.make_config(cls.tmp.name, {"demo": {k: v for k, v in cls.project.items() if k != "id"}}, cls.data)
        helpers.publish(cls.project, cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data, config=cls.cfg)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        st = store.Store(self.data, "demo")
        for t in st.threads(drafts=True):   # each test starts with no comments
            os.unlink(st._thread_path(t["id"]))
        for state in ("pending", "done"):
            directory = st._queue_dir(state)
            for name in os.listdir(directory) if os.path.isdir(directory) else []:
                os.unlink(os.path.join(directory, name))

    def login(self, name="Ann Lee"):
        client = Forms(self.base)
        self.assertEqual(client.login(name)[0], 200)
        return client

    def post(self, client, path, **fields):
        return client.form("/api/p/demo/ui/" + path, fields)

    def comment(self, client, text="A comment.", node="01-intro"):
        status, body, headers = self.post(client, "comments", anchor=json.dumps({"type": "plan", "node": node}), text=text)
        self.assertEqual(status, 200, body)
        return json.loads(headers["HX-Trigger"])["desk-select"]["id"], body

    def test_the_page_renders_the_comments_list_and_the_thread_named_in_the_url(self):
        ann = self.login()
        tid, _ = self.comment(ann, "Rendered in the page.")
        status, page, headers = ann.html("/?project=demo&thread=" + tid)
        self.assertEqual(status, 200)
        self.assertIn('id="comments-list" data-project="demo"', page)
        self.assertIn("Rendered in the page.", page)
        self.assertIn('class="thread thread-detail" data-thread="{}"'.format(tid), page)
        self.assertIn('id="sel-thread" name="sel" value="{}"'.format(tid), page)
        self.assertEqual(headers["Cache-Control"], "private, no-cache")
        self.assertEqual(ann.call("/?project=demo&thread=" + tid, headers={"If-None-Match": headers["ETag"]})[0], 304)
        # unbundled (no assets.build): the files one by one, theme.js first in <head>
        head = page[:page.index("</head>")]
        self.assertIn('<script src="/static/js/theme.js"></script>', head)
        self.assertIn('<script type="module" src="/static/js/main.js"></script>', page)
        # logged out: the page without comments; an unknown thread: no detail
        status, anon, _ = Forms(self.base).html("/?thread=" + tid)
        self.assertEqual(status, 200)
        self.assertNotIn("Rendered in the page.", anon)
        self.assertNotIn("thread-detail", ann.html("/?thread=c-20260101T000000-000000")[1])
        # the project from the cookie the page sets
        ann.cookie += "; rd_project=demo"
        self.assertIn('data-project="demo"', ann.html("/")[1])

    def test_the_list_is_polled_with_its_etag_and_filtered_on_the_server(self):
        ann = self.login()
        first, _ = self.comment(ann, "about the intro")
        second, _ = self.comment(ann, "another thought")
        status, html, headers = ann.html("/api/p/demo/ui/comments?open=1")
        self.assertEqual(status, 200)
        self.assertCountEqual(re.findall(r'data-id="(c-[^"]+)"', html), [second, first])   # (newest first: test_render)
        self.assertNotIn("threads-json", html)
        self.assertEqual({t["id"] for t in ann.call("/api/p/demo/ui/marks?id=" + first)[1]["threads"]}, {first})
        both = ann.call("/api/p/demo/ui/marks?id={}&id={}".format(first, second))   # (parts combine: one request)
        self.assertEqual({t["id"] for t in both[1]["threads"]}, {first, second})
        request = urllib.request.Request(ann.base + "/api/p/demo/ui/marks?id={}&id={}".format(first, second),
                                         headers={"If-None-Match": both[2]["ETag"], "Cookie": ann.cookie})
        with self.assertRaises(urllib.error.HTTPError) as cached:   # (urllib raises on 304)
            urllib.request.urlopen(request)
        self.assertEqual(cached.exception.code, 304)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(ann.call("/api/p/demo/ui/comments?open=1", headers={"If-None-Match": headers["ETag"]})[0], 304)
        self.assertEqual(re.findall(r'data-id="(c-[^"]+)"', ann.html("/api/p/demo/ui/comments?open=1&q=THOUGHT")[1]), [second])
        self.post(ann, "thread/{}/status".format(first), status="resolved")
        status, html, again = ann.html("/api/p/demo/ui/comments?open=1", headers={"If-None-Match": headers["ETag"]})
        self.assertEqual(status, 200)   # changed: a new list
        self.assertEqual(re.findall(r'data-id="(c-[^"]+)"', html), [second])
        self.assertEqual(len(re.findall(r'data-id="(c-[^"]+)"', ann.html("/api/p/demo/ui/comments")[1])), 2)   # open only off
        self.assertEqual(Forms(self.base).call("/api/p/demo/ui/comments")[0], 401)

    def test_a_new_comment_answers_with_the_list_and_its_detail_out_of_band(self):
        ann = self.login()
        status, body, headers = self.post(ann, "comments", anchor=json.dumps({"type": "plan", "node": "01-intro"}),
                                          text="Posted with htmx.", author="Mallory", sel="", open="1")
        self.assertEqual(status, 200, body)
        events = json.loads(headers["HX-Trigger"])
        tid = events["desk-select"]["id"]
        self.assertEqual(events["desk-say"]["text"], "Comment added")
        self.assertIn('<div hx-swap-oob="true" id="comments-list"', body)
        self.assertIn('<div id="detail" class="detail" hx-swap-oob="innerHTML">', body)
        self.assertIn('data-thread="{}"'.format(tid), body)
        self.assertEqual(store.Store(self.data, "demo").thread(tid)["messages"][0]["author"], "Ann Lee")
        # an empty text is refused (the store), as JSON for the page to say
        status, body, _ = self.post(ann, "comments", anchor=json.dumps({"type": "plan", "node": "01-intro"}), text="  ")
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))

    def test_reply_resolve_reopen_each_answer_with_the_servers_state(self):
        ann = self.login()
        tid, _ = self.comment(ann)
        status, body, headers = self.post(ann, "thread/{}/reply".format(tid), text="A reply.", sel=tid)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(headers["HX-Trigger"]), {"desk-reply-sent": {"thread": tid}})
        self.assertIn(">A reply.</div>", body)
        self.assertIn('hx-swap-oob="innerHTML"', body)
        # a button posts the status it shows: a second click of Resolve sent before the page changed resolves again,
        # it never toggles back
        for _ in range(2):
            status, body, headers = self.post(ann, "thread/{}/status".format(tid), status="resolved", sel=tid)
            self.assertEqual(status, 200)
            self.assertIn('data-status="resolved"', body)
            self.assertIn(">Reopen</button>", body)
        self.assertEqual(store.Store(self.data, "demo").thread(tid)["status"], "resolved")
        # the list's own row action, with another thread selected: no detail in the answer
        status, body, headers = self.post(ann, "thread/{}/status".format(tid), status="open", sel="")
        self.assertNotIn("hx-swap-oob=\"innerHTML\"", body)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-say"]["text"], "Comment reopened")

    def test_delete_only_by_the_author_and_a_gone_thread_is_a_409(self):
        ann, bob = self.login(), self.login("Bob")
        tid, _ = self.comment(ann)
        self.assertEqual(self.post(bob, "thread/{}/delete".format(tid), all="1")[0], 403)
        self.post(bob, "thread/{}/reply".format(tid), text="Bob's reply")
        bob_msg = store.Store(self.data, "demo").thread(tid)["messages"][1]["id"]
        self.assertEqual(self.post(ann, "thread/{}/delete".format(tid), message=bob_msg)[0], 403)
        status, body, headers = self.post(bob, "thread/{}/delete".format(tid), message=bob_msg, sel=tid)
        self.assertEqual(status, 200)
        self.assertNotIn("Bob&#x27;s reply", body)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-say"]["text"], "Message deleted")
        status, body, _ = self.post(ann, "thread/{}/delete".format(tid), all="1", sel=tid)
        self.assertEqual(status, 200)
        self.assertIn("This comment is gone.", body)
        status, body, _ = self.post(ann, "thread/{}/reply".format(tid), text="too late")
        self.assertEqual((status, json.loads(body).get("gone")), (409, True))

    def test_stop_a_queued_request_and_a_second_stop_is_a_409(self):
        ann = self.login()
        tid, _ = self.comment(ann, "@claude please look")
        status, view, headers = ann.html("/api/p/demo/ui/thread/{}/view".format(tid))
        self.assertIn("request-chip queued", view)
        self.assertIn('hx-trigger="every 4000ms, desk-refresh"', view)
        self.assertEqual(ann.call("/api/p/demo/ui/thread/{}/view".format(tid), headers={"If-None-Match": headers["ETag"]})[0], 304)
        status, body, headers = self.post(ann, "thread/{}/stop".format(tid), sel=tid)
        self.assertEqual(status, 200)
        self.assertIn("Stopped by Ann Lee.", body)
        self.assertNotIn("request-chip", body)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-say"]["text"], "Request cancelled")
        self.assertEqual(self.post(ann, "thread/{}/stop".format(tid))[0], 409)
        self.assertEqual(store.Store(self.data, "demo").queue(), [])

    def test_a_working_request_shows_its_steps_in_the_detail(self):
        ann = self.login()
        tid, _ = self.comment(ann, "@claude please look")
        st = store.Store(self.data, "demo")
        st.claim(tid, "reading")
        st.step(tid, [e["message"] for e in st.queue() if e["thread"] == tid], "Read intro.tex")
        html = ann.html("/api/p/demo/ui/thread/{}?poll=900".format(tid))[1]
        self.assertIn('class="spinner"', html)
        self.assertNotIn("Claude is working…", html)
        self.assertIn('<span class="request-step-text">Read intro.tex</span>', html)
        self.assertIn("<ol class=\"request-activity\"", html)
        self.assertIn('hx-trigger="every 900ms, desk-refresh"', html)
        st.reply(tid, store.CLAUDE, "Done.")
        status, view, _ = ann.html("/api/p/demo/ui/thread/{}/view".format(tid))
        self.assertNotIn("request-chip", view)
        self.assertIn('hx-trigger="desk-refresh"', view)   # nothing pending: no more polls

    def test_drafts_are_kept_as_typed_posted_and_only_their_authors(self):
        ann, bob = self.login(), self.login("Bob")
        anchor = json.dumps({"type": "plan", "node": "01-intro"})
        self.assertEqual(self.post(ann, "drafts", anchor=anchor, text="")[0], 204)   # nothing typed: no draft
        status, body, headers = self.post(ann, "drafts", anchor=anchor, text="half")
        self.assertEqual(status, 200, body)
        did = json.loads(headers["HX-Trigger"])["desk-draft"]["id"]
        self.assertIn('<span id="composer-draft" hx-swap-oob="true"><input type="hidden" name="draft" value="{}">'.format(did), body)
        self.assertIn("Delete draft", body)
        self.assertEqual(store.Store(self.data, "demo").thread(did, drafts=True)["status"], "draft")
        self.assertEqual(self.post(ann, "drafts", anchor=anchor, text="half written", draft=did)[0], 200)
        self.assertNotIn(did, bob.html("/api/p/demo/ui/comments?open=1")[1])
        self.assertIn('class="chip draft"', ann.html("/api/p/demo/ui/comments?open=1")[1])
        self.assertEqual(self.post(bob, "drafts", anchor=anchor, text="mine now", draft=did)[0], 403)
        status, body, headers = self.post(ann, "comments", anchor=anchor, text="half written, done", draft=did, sel=did)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-select"]["id"], did)
        thread = store.Store(self.data, "demo").thread(did)
        self.assertEqual((thread["status"], thread["messages"][0]["text"]), ("open", "half written, done"))
        self.assertEqual(self.post(ann, "drafts", anchor=anchor, text="late save", draft=did)[0], 204)   # posted already
        # emptied: the draft goes; Delete draft from its row
        did2 = json.loads(self.post(ann, "drafts", anchor=anchor, text="x")[2]["HX-Trigger"])["desk-draft"]["id"]
        status, body, _ = self.post(ann, "drafts", anchor=anchor, text="", draft=did2)
        self.assertIn('name="draft" value=""', body)
        self.assertRaises(store.Gone, store.Store(self.data, "demo").thread, did2, True)
        did3 = json.loads(self.post(ann, "drafts", anchor=anchor, text="y")[2]["HX-Trigger"])["desk-draft"]["id"]
        status, body, headers = self.post(ann, "thread/{}/discard".format(did3), sel=did3)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-select"], {"id": None})
        self.assertIn("Select a plan node", body)

    def test_the_composer_of_a_source_comment(self):
        ann = self.login()
        anchor = {"type": "source", "file": "sec/intro.tex", "line": 3, "end_line": 3, "quote": "First paragraph.",
                  "sha": "x", "dirty": False}
        status, html, _ = ann.html("/api/p/demo/ui/compose?ask=1&anchor=" + urllib.parse.quote(json.dumps(anchor)))
        self.assertEqual(status, 200)
        self.assertIn("<h2>sec/intro.tex:3</h2>", html)
        self.assertIn('<input type="hidden" name="ask" value="1">', html)
        self.assertEqual(ann.call("/api/p/demo/ui/compose?anchor=" + urllib.parse.quote(json.dumps({"type": "plan", "node": "x"})))[0], 400)
        # posted from an editor copy that is not the file on disk: refused, nothing stored
        status, body, _ = self.post(ann, "comments", anchor=json.dumps(anchor), text="on stale text")
        self.assertEqual(status, 409)
        self.assertEqual(store.Store(self.data, "demo").threads(), [])

    def test_html_and_json_are_gzipped_when_large_and_accepted(self):
        ann = self.login()
        for i in range(5):
            self.comment(ann, "A comment long enough to make the list larger than a kilobyte, number {}.".format(i))
        status, body, headers = ann.call("/api/p/demo/ui/comments", headers={"Accept-Encoding": "gzip, deflate"})
        self.assertEqual((status, headers["Content-Encoding"]), (200, "gzip"))
        self.assertIn(b"number 4.", gzip.decompress(body))
        status, body, headers = ann.call("/api/p/demo/comments", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(len(json.loads(gzip.decompress(body))), 5)
        self.assertIsNone(ann.call("/api/p/demo/comments")[2]["Content-Encoding"])      # not asked for
        self.assertIsNone(ann.call("/api/session", headers={"Accept-Encoding": "gzip"})[2]["Content-Encoding"])   # small
        status, body, headers = ann.call("/api/p/demo/plan", headers={"Accept-Encoding": "gzip"})
        self.assertIn("nodes", json.loads(gzip.decompress(body)) if headers["Content-Encoding"] else body)


class AssetsTest(unittest.TestCase):
    def test_without_esbuild_the_page_loads_its_files_one_by_one(self):
        said = []
        with mock.patch.object(assets, "ESBUILD", "/nonexistent/esbuild"):
            built = assets.build(log=said.append)
        self.assertFalse(built.bundled)
        self.assertIn("warning: no esbuild", said[0])
        self.assertIn('<script type="module" src="/static/js/main.js"></script>', built.body())
        self.assertIsNone(built.path("app.js"))

    def test_relative_urls_in_the_css_are_made_absolute(self):
        css = assets.css_text()
        self.assertIn("url(/static/vendor/pdfjs/images/loading-icon.gif", css.replace('"', ""))
        self.assertIn("url(#alttext-manager-mask)", css)
        self.assertNotIn("url(images/", css)

    @unittest.skipUnless(os.path.isfile(assets.ESBUILD), "no esbuild: npm install in the repository root")
    def test_bundled_assets_are_hashed_immutable_and_gzipped(self):
        built = assets.build(log=lambda text: None)
        self.assertTrue(built.bundled)
        self.assertEqual(assets.build(log=lambda text: None).names, built.names)   # the same static/: the same build
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        srv = server.make_server(tmp.name, 0, quiet=True)
        srv.RequestHandlerClass.app.assets = built
        import threading
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        client = Client("http://127.0.0.1:{}".format(srv.server_address[1]))
        page = client.call("/")[1].decode()
        head = page[:page.index("</head>")]
        self.assertIn('<script src="/assets/{}"></script>'.format(built.names["head"]), head)
        self.assertIn('<link rel="stylesheet" href="/assets/{}">'.format(built.names["css"]), head)
        self.assertIn('<script src="/assets/{}"></script>'.format(built.names["js"]), page)
        self.assertNotIn("/static/js/main.js", page)
        status, body, headers = client.call("/assets/" + built.names["js"], headers={"Accept-Encoding": "gzip"})
        self.assertEqual((status, headers["Cache-Control"], headers["Content-Encoding"]),
                         (200, "public, max-age=31536000, immutable", "gzip"))
        self.assertIn(b"htmx", gzip.decompress(body))
        self.assertEqual(client.call("/assets/" + built.names["js"])[2]["Content-Encoding"], None)
        self.assertEqual(client.call("/assets/app.000000000000.js")[0], 404)
        self.assertEqual(client.call("/assets/..%2fmanifest.json")[0], 404)


if __name__ == "__main__":
    unittest.main()
