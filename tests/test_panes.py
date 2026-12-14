"""The plan tree, a plan node's detail, the items to decide and the plan sync icon rendered
on the server (server.py ui, index; panes.py), and the comments list's data without messages."""
import json
import os
import re
import tempfile
import unittest

from reviewdesk import panes, render, server, store
from tests import helpers
from tests.test_ui import Forms, threads_json


class PanesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        cls.cfg = helpers.make_config(cls.tmp.name, {"demo": {k: v for k, v in cls.project.items() if k != "id"}}, cls.data)
        helpers.publish(cls.project, cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data, config=cls.cfg)
        directory = os.path.join(cls.data, "bundles", "demo")
        with open(os.path.join(directory, "current")) as handle:
            current = handle.read().strip()
        with open(os.path.join(directory, current, "hitl.json")) as handle:
            cls.item = json.load(handle)["items"][0]["id"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def login(self, name="Ann Lee"):
        client = Forms(self.base)
        self.assertEqual(client.login(name)[0], 200)
        return client

    def post(self, client, path, **fields):
        return client.form("/api/p/demo/ui/" + path, fields)

    def test_the_page_renders_the_plan_tree_the_items_and_the_node_named_in_the_url(self):
        ann = self.login()
        status, page, _ = ann.html("/?project=demo&node=01-intro")
        self.assertEqual(status, 200)
        self.assertIn('id="plan-list" data-project="demo"', page)
        self.assertIn('class="row plan-row selected" style="padding-left:20px" data-id="01-intro"', page)
        self.assertIn('id="hitl-list" data-project="demo"', page)
        self.assertIn('class="row hitl-row" data-id="{}"'.format(self.item), page)
        self.assertIn('<span id="plan-sync" class="status-icon" role="img" data-project="demo" hidden></span>', page)   # no plan_sync config
        self.assertIn('<section class="goal-tab" data-node="01-intro">', page)
        self.assertIn('id="sel-pick" name="pick" value="plan:01-intro"', page)
        self.assertIn('id="count-plan">2<', page)
        page = ann.html("/?project=demo&item=" + self.item)[1]
        self.assertIn('class="verdict-box"', page)
        self.assertIn("Comment on this item", page)

    def test_the_plan_tree_is_polled_with_its_etag_filtered_and_folded_from_a_cookie(self):
        ann = self.login()
        status, html, headers = ann.html("/api/p/demo/ui/plan")
        self.assertEqual(status, 200)
        self.assertEqual(re.findall(r'class="row plan-row[^"]*"[^>]*data-id="([^"]+)"', html), ["00-root", "01-intro"])
        self.assertIn('data-status-edit="01-intro" data-status-kind="plan" data-status="trial"', html)
        self.assertEqual(ann.call("/api/p/demo/ui/plan", headers={"If-None-Match": headers["ETag"]})[0], 304)
        self.assertIn("No plan node matches.", ann.html("/api/p/demo/ui/plan?pq=nothing-like-it")[1])
        self.assertEqual(re.findall(r'plan-row[^"]*"[^>]*data-id="([^"]+)"', ann.html("/api/p/demo/ui/plan?pq=intro")[1]),
                         ["00-root", "01-intro"])   # a match and its ancestors
        ann.cookie += "; rd_fold_demo=00-root"   # folded by the page (main.js toggleFold)
        html = ann.html("/api/p/demo/ui/plan")[1]
        self.assertIn('data-fold="00-root">▸</span>', html)
        self.assertNotIn('data-id="01-intro"', html)

    def test_the_comments_list_carries_no_messages_and_a_click_loads_the_thread(self):
        ann = self.login()
        long = "word " * 60
        status, body, headers = self.post(ann, "comments", anchor=json.dumps({"type": "plan", "node": "01-intro"}), text=long)
        tid = json.loads(headers["HX-Trigger"])["desk-select"]["id"]
        html = ann.html("/api/p/demo/ui/comments")[1]
        data = ann.call("/api/p/demo/ui/marks?id=" + tid)[1]["threads"][0]
        self.assertNotIn("messages", data)
        self.assertEqual((data["n"], data["author"], len(data["brief"])), (1, "Ann Lee", render.BRIEF + 1))
        self.assertNotIn(long.strip(), html)   # the row: its brief only
        self.assertIn(long.strip(), ann.html("/api/p/demo/ui/thread/" + tid)[1])

    def test_a_plan_node_detail_its_comment_angles_and_goal(self):
        ann = self.login()
        status, html, headers = ann.html("/api/p/demo/ui/plan/01-intro")
        self.assertEqual(status, 200)
        self.assertIn('<form class="composer node-comment"', html)
        self.assertIn('class="add-as-angle"', html)
        self.assertIn('id="detail-stamp" hidden data-src="plan/01-intro"', html)
        self.assertEqual(ann.call("/api/p/demo/ui/plan/01-intro", headers={"If-None-Match": headers["ETag"]})[0], 304)
        # a comment from the node's box: the selection stays on the node, its detail comes back with the thread
        anchor = json.dumps({"type": "plan", "node": "01-intro"})
        status, body, headers = self.post(ann, "comments", anchor=anchor, text="On the node.", pick="plan:01-intro")
        self.assertEqual(status, 200, body)
        events = json.loads(headers["HX-Trigger"])
        self.assertNotIn("desk-select", events)
        self.assertIn('<div id="detail" class="detail" hx-swap-oob="innerHTML">', body)
        self.assertIn('id="thread-view-', body)
        self.assertIn(">On the node.</div>", body)
        # Add as angle: the box's text (kept as a draft) becomes an angle, the draft gone with it
        status, body, headers = self.post(ann, "drafts", anchor=anchor, text="An angle of my own", pick="plan:01-intro")
        self.assertNotIn("HX-Trigger", headers)   # (no desk-draft: the selection stays on the node)
        draft = re.search(r'name="draft" value="([^"]+)"', body).group(1)
        status, body, headers = self.post(ann, "angle/plan:01-intro/propose", text="An angle of my own", draft=draft,
                                          node="01-intro", pick="plan:01-intro")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-say"]["text"], "Angle added")
        self.assertIn('<span class="angle-statement">An angle of my own</span>', body)
        self.assertRaises(store.Gone, store.Store(self.data, "demo").thread, draft, True)
        proposal = store.Store(self.data, "demo").angles("plan:01-intro")["proposals"][0]["id"]
        edit = ann.html("/api/p/demo/ui/angle/plan:01-intro/{}/edit?node=01-intro".format(proposal))[1]
        self.assertIn('name="statement" value="An angle of my own"', edit)
        status, body, headers = self.post(ann, "angle/plan:01-intro/choose", id=proposal, node="01-intro", pick="plan:01-intro")
        self.assertEqual(status, 200, body)
        self.assertIn('class="angle chosen"', body)
        self.assertIn("desk-plan", json.loads(headers["HX-Trigger"]))
        self.assertIn('✓ 1 angle</span>', body)   # the tree's chip, out of band
        # the goal
        status, body, headers = self.post(ann, "goal/01-intro", goal="The reader learns why.", pick="plan:01-intro")
        self.assertEqual(status, 200, body)
        self.assertIn("Goal of 01-intro saved", json.loads(headers["HX-Trigger"])["desk-say"]["text"])
        self.assertIn('<p class="takeaway">The reader learns why.</p>', body)

    def test_a_status_picked_answers_with_the_tree(self):
        ann = self.login()
        status, body, headers = self.post(ann, "status", kind="plan", node="01-intro", status="done", pick="plan:01-intro")
        self.assertEqual(status, 200, body)
        events = json.loads(headers["HX-Trigger"])
        self.assertIn("01-intro: trial → done", events["desk-say"]["text"])
        self.assertIn("desk-plan", events)
        self.assertIn('<div hx-swap-oob="true" id="plan-list"', body)
        self.assertIn('<span class="status st-done" title="done">✓</span>', body)
        self.assertEqual(self.post(ann, "status", kind="plan", node="01-intro", status="nonsense")[0], 400)
        self.post(ann, "status", kind="plan", node="01-intro", status="trial")

    def test_a_verdict_settles_the_item_and_withdraw_brings_it_back(self):
        ann = self.login()
        status, body, headers = self.post(ann, "verdict", item=self.item, verdict="approve", pick="hitl:" + self.item)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(headers["HX-Trigger"])["desk-say"]["text"], "Approved; queued for Claude")
        self.assertIn('<div hx-swap-oob="true" id="hitl-list"', body)
        self.assertNotIn('class="row hitl-row" data-id="{}"'.format(self.item), body)
        self.assertIn("1 settled item hidden", body)
        self.assertIn("Withdraw the verdict on this item", body)
        self.assertIn('class="chip verdict ok"', ann.html("/api/p/demo/ui/hitl?settled=1")[1])
        status, body, _ = self.post(ann, "verdict", item=self.item, verdict="withdraw", pick="hitl:" + self.item)
        self.assertIn('class="row hitl-row selected" data-id="{}"'.format(self.item), body)   # (the item shown: pick)
        self.assertIn('class="approve"', body)

    def test_the_plan_sync_icon(self):
        self.assertIn('data-state="running"', panes.plan_sync({"state": "running"}))
        icon = panes.plan_sync({"state": "ok", "finished": "2026-01-01T00:00:00Z", "changes": ["a", "b"]})
        self.assertIn('class="status-icon ok"', icon)
        self.assertIn("2 changes", icon)
        self.assertIn(" hidden", self.login().html("/api/p/demo/ui/plansync")[1])


if __name__ == "__main__":
    unittest.main()
