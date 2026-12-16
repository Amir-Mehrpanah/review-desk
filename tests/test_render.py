import datetime
import json
import re
import unittest

from reviewdesk import render


def thread(tid, text, author="Ann Lee", status="open", anchor=None, **extra):
    t = {"id": tid, "status": status, "author": author, "created": "2026-12-01T10:00:00Z",
         "updated": extra.pop("updated", "2026-12-01T10:00:00Z"),
         "anchor": anchor or {"type": "plan", "node": "01-intro"},
         "messages": [{"id": "m-" + tid, "author": author, "time": "2026-12-01T10:00:00Z", "text": text}]}
    t.update(extra)
    return t


def ctx(**kw):
    return render.Ctx("demo", kw.pop("user", "Ann Lee"), {"01-intro": "Intro"},
                      [{"id": "h1", "text": "Keep the formula?", "plain": True}], "b1", None, kw.pop("poll", 4000), kw.pop("reads", None))


def threads_json(html):
    found = re.search(r'<script type="application/json" id="threads-json"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(found.group(1))


class ListTest(unittest.TestCase):
    def test_rows_are_the_listed_threads_newest_first_and_carry_no_json(self):
        ts = [thread("c-1", "first", updated="2026-12-01T10:00:00Z"),
              thread("c-2", "second", updated="2026-12-02T10:00:00Z"),
              thread("c-3", "closed", status="resolved")]
        html, etag = render.comments_list(ts, ctx())
        self.assertEqual(re.findall(r'data-id="(c-\d)"', html), ["c-2", "c-1"])   # open only, newest first
        self.assertNotIn("threads-json", html)   # the marks and pins come from ui/marks
        html_all = render.comments_list(ts, ctx(), open_only=False)[0]
        self.assertEqual(re.findall(r'data-id="(c-\d)"', html_all), ["c-2", "c-1", "c-3"])
        self.assertIn('class="chip ok">resolved', html_all)
        self.assertIn('row-reopen', html_all)
        self.assertEqual(re.findall(r'data-id="(c-\d)"', render.comments_list(ts, ctx(), q="SECOND")[0]), ["c-2"])
        self.assertIn("No open comments.", render.comments_list([], ctx())[0])

    def test_text_is_escaped_and_the_json_cannot_end_its_script(self):
        evil = '</script><script>alert(1)</script> & "quotes"'
        html = render.comments_list([thread("c-1", evil, author='<b>x</b>')], ctx(user="<b>x</b>"))[0]
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("</script>", html)
        self.assertIn("&lt;/script&gt;&lt;script&gt;alert(1)", html)
        self.assertEqual(render.mark_data(thread("c-1", evil, author="<b>x</b>"))["brief"], evil)   # (no messages, a brief of the first)

    def test_the_etag_follows_the_content_and_is_the_same_out_of_band(self):
        ts = [thread("c-1", "a")]
        html, etag = render.comments_list(ts, ctx())
        self.assertEqual(render.comments_list(ts, ctx())[1], etag)
        oob, oob_etag = render.comments_list(ts, ctx(), oob=True)
        self.assertEqual(oob_etag, etag)
        self.assertIn('hx-swap-oob="true"', oob)
        self.assertNotIn("hx-swap-oob", html)
        self.assertIn('data-etag="{}"'.format(etag.strip('"')), html)
        self.assertNotEqual(render.comments_list([thread("c-1", "b")], ctx())[1], etag)
        self.assertNotEqual(render.comments_list(ts, ctx(), selected="c-1")[1], etag)

    def test_a_poll_with_the_previous_snapshot_answers_only_the_changed_rows(self):
        busy = {"state": "working", "time": "2026-12-01T10:00:00Z"}
        ts = [thread("c-%d" % i, "text %d" % i, updated="2026-12-0%dT10:00:00Z" % i) for i in range(1, 6)]
        ts[0] = dict(ts[0], request={"state": "queued", "time": "2026-12-01T10:00:00Z"})   # pending: the poll interval stays
        full, _, snap, meta = render.comments_poll(ts, ctx())
        self.assertIsNone(meta)
        ts[2] = dict(ts[2], request=busy)
        delta, etag, snap2, meta = render.comments_poll(ts, ctx(), prev=snap)
        self.assertEqual(meta, {"count": 5})
        self.assertEqual(delta.count("hx-swap-oob"), 1)
        self.assertIn("outerHTML:#comments-list .thread-row[data-id='c-3']", delta)
        self.assertLess(len(delta), len(full) / 3)
        self.assertEqual(etag, render.comments_list(ts, ctx())[1])
        added = ts + [thread("c-0", "oldest", updated="2026-11-01T10:00:00Z")]
        delta, _, _, meta = render.comments_poll(added, ctx(), prev=snap2)
        self.assertIn('beforeend:#comments-list', delta)
        delta, _, _, meta = render.comments_poll(ts[:2], ctx(), prev=snap2)
        self.assertEqual(delta.count('hx-swap-oob="delete:'), 3)
        reordered = [dict(ts[0], updated="2026-12-09T10:00:00Z")] + ts[1:]
        self.assertIsNone(render.comments_poll(reordered, ctx(), prev=snap2)[3])

    def test_the_list_polls_faster_while_a_request_is_pending(self):
        idle = render.comments_list([thread("c-1", "a")], ctx(poll=1000))[0]
        busy = render.comments_list([thread("c-1", "a", request={"state": "queued", "time": "2026-12-01T10:00:00Z"})],
                                    ctx(poll=1000))[0]
        self.assertIn('hx-trigger="every 5000ms, desk-refresh"', idle)
        self.assertIn('hx-trigger="every 1000ms, desk-refresh"', busy)
        self.assertNotIn('class="chip note', busy)   # queued, nothing unread: no chip

    def test_mark_data_carries_the_request_state_so_a_state_change_changes_the_marks_etag(self):
        import json
        plain, queued = thread("c-1", "a"), thread("c-1", "a", request={"state": "queued", "time": "2026-12-01T10:00:00Z"})
        work = thread("c-1", "a", request={"state": "working", "time": "2026-12-01T10:00:00Z", "note": "x"})
        self.assertNotIn("request", render.mark_data(plain))
        self.assertEqual(render.mark_data(queued)["request"], {"state": "queued"})
        self.assertEqual(render.mark_data(work)["request"], {"state": "working"})
        body = lambda t: json.dumps(render.mark_data(t), sort_keys=True)
        self.assertEqual(len({body(plain), body(queued), body(work)}), 3)

    def test_the_count_chip_counts_unread_replies_for_the_viewer(self):
        def msg(i, author):
            return {"id": i, "author": author, "time": "2026-12-01T10:00:00Z", "text": "x"}
        t = thread("c-1", "a")
        self.assertEqual(render.comment_chip([t], ctx()), "")   # a thread the viewer started, no replies
        t["messages"] += [msg("m2", "Claude"), msg("m3", "Ann Lee"), msg("m4", "Bob")]
        self.assertEqual(render.unread(t, "Ann Lee", {}), 2)   # own messages are not counted
        self.assertEqual(render.comment_chip([t], ctx()), '<span class="chip note" title="2 unread replies">2</span>')
        self.assertEqual(render.unread(t, "Ann Lee", {"c-1": "m2"}), 1)   # after the last one seen
        self.assertEqual(render.unread(t, "Ann Lee", {"c-1": "m4"}), 0)
        self.assertEqual(render.unread(t, "Cat", {}), 0)   # never opened and never wrote: no own message to count after
        other = thread("c-2", "b")
        other["messages"].append(msg("n2", "Claude"))
        both = render.comment_chip([t, other, thread("c-3", "c", status="resolved")], ctx())
        self.assertIn(">3<", both)   # summed over the open threads, not the resolved one
        self.assertEqual(render.comment_chip([t], ctx(reads={"c-1": "m4"})), "")

    def test_the_count_chip_is_blue_while_claude_works_with_an_ellipsis_for_no_unread(self):
        work = thread("c-1", "a", request={"state": "working", "time": "2026-12-01T10:00:00Z"})
        queued = thread("c-2", "b", request={"state": "queued", "time": "2026-12-01T10:00:00Z"})
        self.assertEqual(render.comment_chip([queued], ctx()), "")
        blue = render.comment_chip([work], ctx())
        self.assertIn('class="chip note working"', blue)
        self.assertIn('title="Claude is working"', blue)
        self.assertIn('class="spinner"', blue)
        self.assertNotIn("…", blue)
        work["messages"].append({"id": "m2", "author": "Claude", "time": "t", "text": "x"})
        self.assertIn(">1<", render.comment_chip([work], ctx()))
        before = render.comments_list([work], ctx())[1]
        self.assertNotEqual(before, render.comments_list([work], ctx(reads={"c-1": "m2"}))[1])   # reading changes the ETag
        self.assertIn('class="chip note working"', render.comments_list([work], ctx())[0])

    def test_row_actions_resolve_and_delete_post_with_htmx_and_a_draft_has_delete_only(self):
        mine, theirs = thread("c-1", "mine"), thread("c-2", "theirs", author="Bob")
        draft = thread("c-3", "half", status="draft")
        html = render.comments_list([mine, theirs, draft], ctx())[0]
        row = lambda tid: re.search(r'<div class="row thread-row[^"]*" data-id="{}">.*?</span></div>'.format(tid), html, re.S).group(0)
        self.assertIn('hx-post="/api/p/demo/ui/thread/c-1/status"', row("c-1"))
        self.assertIn('hx-disabled-elt="this"', row("c-1"))
        self.assertIn("&quot;status&quot;:&quot;resolved&quot;", row("c-1"))
        self.assertIn('class="row-act row-delete"', row("c-1"))
        self.assertIn('data-del="comment"', row("c-1"))
        self.assertNotIn("ui/thread/c-1/delete", row("c-1"))            # the one shared confirmation posts it
        self.assertNotIn("row-delete", row("c-2"))                      # not all of its messages are mine
        self.assertNotIn("row-resolve", row("c-3"))
        self.assertIn('data-del="draft"', row("c-3"))
        self.assertNotIn("<details", row("c-3"))
        self.assertIn('class="chip draft"', row("c-3"))

    def test_anchor_labels(self):
        c = ctx()
        self.assertEqual(render.anchor_label({"type": "source", "file": "a.tex", "line": 3, "end_line": 5}, c), "a.tex:3-5")
        self.assertEqual(render.anchor_label({"type": "source", "file": "a.tex", "line": 3, "end_line": 3}, c), "a.tex:3")
        self.assertEqual(render.anchor_label({"type": "plan", "node": "01-intro"}, c), "Plan: Intro")
        self.assertEqual(render.anchor_label({"type": "plan", "node": "zz"}, c), "Plan: zz")
        self.assertEqual(render.anchor_label({"type": "hitl", "item": "h1"}, c), "To decide Keep the formula?")
        self.assertEqual(render.anchor_label({"type": "pdf", "page": 2}, c), "PDF p2")


class DetailTest(unittest.TestCase):
    def test_a_thread_has_its_reply_form_outside_the_polled_part(self):
        t = thread("c-1", "a question", anchor={"type": "source", "file": "a.tex", "line": 2, "end_line": 2, "quote": "q"})
        html = render.thread_detail(t, ctx())
        view = re.search(r'<div id="thread-view".*?</div></div></div>', html, re.S).group(0)
        self.assertNotIn("<textarea", view)
        self.assertIn('hx-trigger="desk-refresh"', view)                 # nothing pending: not polled
        self.assertIn('name="text"', html)
        self.assertIn('hx-post="/api/p/demo/ui/thread/c-1/reply"', html)
        self.assertIn('hx-sync="this:drop"', html)
        self.assertIn('data-reply-for="c-1"', html)
        self.assertIn("<blockquote>q</blockquote>", html)
        self.assertIn('data-status="open"', html)

    def test_a_resolved_thread_has_no_reply_box_only_reopen(self):
        t = thread("c-1", "done", status="resolved", status_by="Bob")
        html = render.thread_detail(t, ctx())
        self.assertNotIn("<textarea", html)
        self.assertNotIn('type="submit"', html)
        self.assertIn(">Reopen</button>", html)
        self.assertIn("resolved by Bob", html)

    def test_only_ones_own_messages_have_delete(self):
        t = thread("c-1", "mine")
        t["messages"].append({"id": "m-2", "author": "Bob", "time": "2026-12-01T11:00:00Z", "text": "theirs"})
        t["messages"].append({"id": "m-3", "author": "Claude", "time": "2026-12-01T12:00:00Z", "text": "answer",
                              "answers": ["m-c-1"], "model": "opus"})
        html = render.thread_detail(t, ctx())
        self.assertEqual(html.count('class="msg-delete"'), 1)
        self.assertIn("Delete this message and Claude&#x27;s answer?", html)
        self.assertIn("Claude · Opus", html)

    def test_a_pending_request_is_polled_and_a_working_one_shows_its_steps(self):
        queued = thread("c-1", "@claude?", request={"state": "queued", "time": "2026-12-01T10:00:00Z"})
        html, etag = render.thread_view(queued, ctx(poll=700))
        self.assertIn('hx-trigger="every 700ms, desk-refresh"', html)
        self.assertIn("queued — waiting for Claude", html)
        self.assertIn("Cancel this request?", html)
        self.assertNotIn("request-details", html)
        working = thread("c-1", "@claude?", request={"state": "working", "time": "2026-12-01T10:00:00Z", "note": "reading",
                                                     "step": "Read a.tex", "step_time": "2026-12-01T10:01:00Z"})
        steps = [{"time": "2026-12-01T10:00:30Z", "text": "List files"}, {"time": "2026-12-01T10:01:00Z", "text": "Read a.tex"},
                 {"time": "soon", "text": "Odd"}, {"id": "x"}]
        html = render.thread_view(working, ctx(), steps)[0]
        self.assertIn('class="spinner"', html)
        self.assertNotIn("Claude is working…", html)
        self.assertIn('<span class="request-step-text">Read a.tex</span>', html)
        self.assertEqual(re.findall(r"<li>.*?<span>(.*?)</span></li>", html), ["Odd", "Read a.tex", "List files"])
        self.assertEqual(html.count("<time "), 2)                         # no time it cannot read
        self.assertIn("Stop Claude? Changes it already made stay.", html)
        self.assertIn('id="stop-c-1"', html)
        self.assertNotEqual(render.thread_view(working, ctx(), steps[:1])[1], render.thread_view(working, ctx(), steps)[1])

    def test_a_gone_thread_and_a_draft(self):
        self.assertIn("This comment is gone.", render.thread_detail(None, ctx()))
        draft = thread("c-9", "half written", status="draft", claude_chat=True,
                       anchor={"type": "source", "file": "a.tex", "line": 1, "end_line": 1, "quote": "x"})
        html = render.thread_detail(draft, ctx())
        self.assertIn('data-draft="c-9"', html)
        self.assertIn(">half written</textarea>", html)
        self.assertIn('name="draft" value="c-9"', html)
        self.assertIn("Delete draft", html)
        self.assertIn('<input type="hidden" name="ask" value="1">', html)
        self.assertIn("Ask Claude", html)

    def test_a_new_comment_composer_posts_its_anchor_and_keeps_drafts(self):
        anchor = {"type": "source", "file": "a.tex", "line": 4, "end_line": 4, "quote": "<q>", "sha": "abc", "dirty": False}
        html = render.new_comment(ctx(), anchor)
        value = re.search(r'name="anchor" value="([^"]*)"', html).group(1)
        self.assertEqual(json.loads(value.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")), anchor)
        self.assertIn('hx-post="/api/p/demo/ui/comments"', html)
        self.assertIn('hx-post="/api/p/demo/ui/drafts"', html)
        self.assertIn('hx-trigger="input changed delay:800ms, blur"', html)
        self.assertIn('<span id="composer-draft"><input type="hidden" name="draft" value=""></span>', html)
        self.assertIn("<h2>a.tex:4</h2>", html)
        self.assertIn('hx-swap-oob="true"', render.draft_box(ctx(), "c-1", oob=True))


class TimeTest(unittest.TestCase):
    def test_ago_and_when(self):
        now = datetime.datetime(2026, 12, 1, 11, 5, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(render.ago("2026-12-01T11:05:18Z", now), "12 s ago")
        self.assertEqual(render.ago("2026-12-01T11:02:00Z", now), "3 min ago")
        self.assertEqual(render.ago("2026-12-01T10:00:00Z", now), "1 h 5 min ago")
        self.assertEqual(render.ago("never", now), "")
        self.assertRegex(render.when("2026-12-01T10:00:00Z"), r"^2026-12-0[12] \d\d:\d\d$")
        self.assertEqual(render.when("soon"), "soon")


if __name__ == "__main__":
    unittest.main()
