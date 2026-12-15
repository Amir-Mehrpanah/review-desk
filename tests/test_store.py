import contextlib
import io
import json
import multiprocessing
import os
import tempfile
import threading
import unittest
import unittest.mock

from reviewdesk import anchor, auth, cli, store, util

from tests import helpers


class CommentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = store.Store(self.tmp.name, "demo")

    def tearDown(self):
        self.tmp.cleanup()

    def edit(self, old, new, ops, file="f.tex"):
        """Record an exact edit old -> new in the journal (as the desk's save does)."""
        from reviewdesk import journal
        self.store.put_blob(old)
        journal.Journal(self.tmp.name, "demo").append(
            {"file": file, "before": anchor.text_id(old), "after": anchor.text_id(new), "ops": ops,
             "by": {"kind": "editor"}, "text": old})

    def test_place_carries_the_anchor_through_the_journal_and_stores_it_rebased(self):
        old = "a\nkeep \\cite{x} here\nb \\cite{x}\n"
        self.store.put_blob(old)
        t = self.store.add_thread("Ann", anchor.make(old, "f.tex", 2, 2, "\\cite{x}", ch=5), "hi")
        self.assertEqual(self.store.place(t, old)["status"], "exact")
        new = "top\n" + old
        self.edit(old, new, [[0, 0, "top\n"]])
        at = self.store.place(t, new)
        self.assertEqual((at["line"], at["status"]), (3, "moved"))
        stored = self.store.thread(t["id"])["anchor"]
        self.assertEqual((stored["base"], stored["line"], stored["orig_line"]), (anchor.text_id(new), 3, 2))
        self.assertEqual(self.store.blob(stored["base"]), new)
        self.assertEqual(self.store.place(self.store.thread(t["id"]), new)["status"], "moved")

    def test_place_follows_a_chain_of_edits(self):
        v1 = "a\nkeep \\cite{x} here\n"
        v2 = "top\n" + v1
        v3 = v2.replace("keep", "please keep")
        self.store.put_blob(v1)
        t = self.store.add_thread("Ann", anchor.make(v1, "f.tex", 2, 2, "\\cite{x}", ch=5), "hi")
        self.edit(v1, v2, [[0, 0, "top\n"]])
        self.edit(v2, v3, [[6, 0, "please "]])
        at = self.store.place(t, v3)
        self.assertEqual((at["line"], at["ch"], at["end_ch"]), (3, 12, 20))

    def test_place_keeps_a_comment_whose_text_was_edited(self):
        old = "a\nkeep \\cite{x} here\nb \\cite{x}\n"
        self.store.put_blob(old)
        t = self.store.add_thread("Ann", anchor.make(old, "f.tex", 2, 2, "keep \\cite{x} here", ch=0), "@claude look")
        new = old.replace("keep \\cite{x}", "keep \\cite{y}")
        self.edit(old, new, [[12, 1, "y"]])
        at = self.store.place(t, new)
        self.assertEqual((at["line"], at["status"]), (2, "exact"))
        stored = self.store.thread(t["id"])
        self.assertEqual((stored["status"], stored["anchor"]["quote"]), ("open", "keep \\cite{y} here"))
        self.assertEqual(len(self.store.queue()), 1)

    def test_place_removes_a_comment_whose_text_was_deleted(self):
        old = "a\nkeep \\cite{x} here\nb \\cite{x}\n"
        self.store.put_blob(old)
        t = self.store.add_thread("Ann", anchor.make(old, "f.tex", 2, 2, "\\cite{x}", ch=5), "@claude look")
        self.assertEqual(len(self.store.queue()), 1)
        new = old.replace("keep \\cite{x} here\n", "")
        self.edit(old, new, [[2, 18, ""]])
        at = self.store.place(t, new)
        self.assertEqual(at, {"status": "removed", "reason": "its text was deleted"})
        stored = self.store.thread(t["id"])
        self.assertEqual((stored["status"], stored["removed_reason"], t["status"]), ("removed", "its text was deleted", "removed"))
        self.assertTrue(stored["removed_at"])
        self.assertEqual(self.store.queue(), [])     # its request left the queue

    def test_place_without_a_chain_is_unplaced_and_changes_nothing(self):
        old = "a\nkeep \\cite{x} here\n"    # its blob is not kept: an unseen write cannot be reconciled
        t = self.store.add_thread("Ann", anchor.make(old, "f.tex", 2, 2, "\\cite{x}", ch=5), "hi")
        new = "top\n" + old              # an edit the journal does not know
        with self.assertLogs("reviewdesk.store", "WARNING") as logs:
            at = self.store.place(t, new)
        self.assertEqual(at["status"], "unplaced")
        self.assertIn("f.tex", logs.output[0])
        stored = self.store.thread(t["id"])
        self.assertEqual((stored["status"], stored["anchor"]), ("open", t["anchor"]))
        self.edit(old, new, [[0, 0, "top\n"]])      # once recorded, it places
        self.assertEqual(self.store.place(t, new)["status"], "moved")

    def test_a_legacy_anchor_without_a_range_is_unplaced(self):
        legacy = {"type": "source", "file": "f.tex", "line": 2, "end_line": 2, "quote": "two", "before": "one\n", "after": "\n"}
        t = self.store.add_thread("Ann", legacy, "hi")
        with self.assertLogs("reviewdesk.store", "WARNING"):
            self.assertEqual(self.store.place(dict(t), "one\ntwo\n")["status"], "unplaced")
        self.assertEqual(self.store.thread(t["id"])["status"], "open")

    def test_thread_reply_resolve(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "01-intro"}, " First. ")
        self.assertEqual((t["status"], t["author"], t["messages"][0]["text"]), ("open", "Ann", "First."))
        self.store.reply(t["id"], "Bob", "Second.")
        self.store.set_status(t["id"], "Bob", "resolved")
        got = self.store.thread(t["id"])
        self.assertEqual([m["author"] for m in got["messages"]], ["Ann", "Bob"])
        self.assertEqual((got["status"], got["status_by"]), ("resolved", "Bob"))
        self.assertEqual(len(self.store.threads()), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "review", "demo", "comments", t["id"] + ".json")))

    def test_every_anchor_type(self):
        for anchor in ({"type": "source", "file": "a.tex", "line": 3, "end_line": 4, "quote": "q"},
                       {"type": "pdf", "page": 2, "x": 10.26, "y": 20},
                       {"type": "plan", "node": "n"}, {"type": "hitl", "item": "3.1"}):
            self.assertEqual(self.store.add_thread("Ann", anchor, "x")["anchor"]["type"], anchor["type"])
        self.assertEqual(len(self.store.threads()), 4)

    def test_bad_input_is_refused(self):
        for anchor in (None, {"type": "nope"}, {"type": "source", "file": "a.tex"}, {"type": "pdf", "page": "x", "x": 1, "y": 1}):
            with self.assertRaises(store.StoreError):
                self.store.add_thread("Ann", anchor, "x")
        with self.assertRaises(store.StoreError):
            self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "   ")
        with self.assertRaises(store.StoreError):
            self.store.thread("../../etc/passwd")
        with self.assertRaises(store.StoreError):
            self.store.set_status("c-1-a", "Ann", "resolved")

    def test_unknown_anchor_fields_are_dropped(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n", "author": "Mallory", "junk": 1}, "x")
        self.assertEqual(t["anchor"], {"type": "plan", "node": "n"})

    def test_claude_mention_is_queued_and_answer_clears_it(self):
        plain = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "no mention, mail me at ann@claude.example")
        self.assertEqual(self.store.queue(), [])
        t = self.store.add_thread("Ann", {"type": "source", "file": "a.tex", "line": 3, "quote": "q"},
                                  "@Claude is this claim right?")
        self.store.reply(plain["id"], "Bob", "what do you think, @claude?")
        queue = self.store.queue()
        self.assertEqual(sorted(e["thread"] for e in queue), sorted([t["id"], plain["id"]]))
        entry = next(e for e in queue if e["thread"] == t["id"])
        self.assertEqual((entry["asked_by"], entry["anchor"]["file"], entry["project"]), ("Ann", "a.tex", "demo"))
        answered = self.store.reply(t["id"], store.CLAUDE, "Yes, by Theorem 2.")
        self.assertEqual(answered["messages"][-1]["author"], "Claude")
        self.assertEqual([e["thread"] for e in self.store.queue()], [plain["id"]])
        done = self.store.queue("done")
        self.assertEqual((done[0]["thread"], done[0]["answer"]), (t["id"], answered["messages"][-1]["id"]))

    def test_a_model_mention_queues_a_request_for_that_model(self):
        self.assertEqual(store.mention("hi @FABLE and @opus"), (True, "fable"))
        self.assertEqual(store.mention("@claude, then @opus"), (True, None))
        self.assertEqual(store.mention("me@opus.example @opusx"), (False, None))
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@opus is this right?")
        self.assertEqual(self.store.queue()[0]["model"], "opus")
        answer = self.store.reply(t["id"], store.CLAUDE, "Yes.")["messages"][-1]
        self.assertEqual(answer["model"], "opus")
        self.store.reply(t["id"], "Ann", "@claude and this?")
        self.assertNotIn("model", self.store.queue()[0])
        self.assertNotIn("model", store.Store(self.tmp.name, "demo", {}).add_thread(
            "Ann", {"type": "plan", "node": "n"}, "@claude ok")["messages"][-1])

    def test_a_chat_without_a_mention_keeps_the_model_of_its_last_request(self):
        chat = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@fable what is this?", claude_chat=True)
        self.store.reply(chat["id"], store.CLAUDE, "x")
        self.store.reply(chat["id"], "Ann", "and why?")
        self.assertEqual(self.store.queue()[0]["model"], "fable")

    def test_a_request_without_a_mention_asks_the_reviewers_default_model(self):
        self.assertEqual(self.store.set_default_model("Ann", "Opus"), "opus")
        self.assertRaises(store.StoreError, self.store.set_default_model, "Ann", "nosuch")
        chat = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "what is this?", claude_chat=True)
        others = [self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@fable and this?"),
                  self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude and that?"),
                  self.store.add_thread("Bob", {"type": "plan", "node": "n"}, "what is this?", claude_chat=True)]
        models = lambda: {e["thread"]: e.get("model") for e in self.store.queue()}
        self.assertEqual([models()[t["id"]] for t in [chat] + others], ["opus", "fable", None, None])
        self.store.reply(chat["id"], store.CLAUDE, "x")
        self.assertIsNone(self.store.set_default_model("Ann", "default"))
        self.store.reply(chat["id"], "Ann", "and why?")      # a chat keeps the model of its last request
        self.assertEqual(models()[chat["id"]], "opus")

    def test_claude_chat_queues_every_reviewer_message_without_a_mention(self):
        chat = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "what does this mean?", claude_chat=True)
        normal = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "a plain comment")
        self.assertTrue(chat["claude_chat"])
        self.assertNotIn("claude_chat", normal)
        self.assertEqual([(e["thread"], e["text"]) for e in self.store.queue()], [(chat["id"], "what does this mean?")])
        self.store.reply(chat["id"], store.CLAUDE, "It means x.")
        self.assertEqual(self.store.queue(), [])
        self.store.reply(normal["id"], "Bob", "no mention here")
        self.assertEqual(self.store.queue(), [])
        self.store.reply(chat["id"], "Bob", "and why?")
        self.assertEqual([(e["thread"], e["asked_by"]) for e in self.store.queue()], [(chat["id"], "Bob")])

    def test_author_deletes_a_message_and_its_pending_request(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "first")
        t = self.store.reply(t["id"], "Ann", "forgot it: claude, what is this?")
        t = self.store.reply(t["id"], "Ann", "@claude what is this?")
        asked = t["messages"][-1]["id"]
        with self.assertRaises(store.NotYours):
            self.store.delete_message(t["id"], "Bob", asked)
        self.assertEqual(len(self.store.queue()), 1)
        t = self.store.delete_message(t["id"], "Ann", t["messages"][1]["id"])
        self.assertEqual([m["text"] for m in t["messages"]], ["first", "@claude what is this?"])
        t = self.store.delete_message(t["id"], "Ann", asked)
        self.assertEqual(self.store.queue(), [])
        self.assertTrue(self.store.queue("done")[0]["deleted"])
        self.assertEqual(self.store.queue("done")[0]["state"], "deleted")
        self.assertEqual((t["status"], [m["text"] for m in self.store.thread(t["id"])["messages"]]), ("open", ["first"]))

    def test_an_answer_records_the_message_it_answers(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "a note")
        t = self.store.reply(t["id"], "Ann", "@claude what is this?")
        asked = t["messages"][-1]["id"]
        t = self.store.reply(t["id"], store.CLAUDE, "It is a test.")
        self.assertEqual(t["messages"][-1]["answers"], [asked])
        self.assertEqual(self.store.queue("done")[0]["answer"], t["messages"][-1]["id"])

    def test_deleting_a_message_deletes_claude_answer_to_it_and_keeps_the_rest(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "a note")
        t = self.store.reply(t["id"], "Ann", "@claude first?")
        first = t["messages"][-1]["id"]
        t = self.store.reply(t["id"], store.CLAUDE, "answer one")
        t = self.store.reply(t["id"], "Ann", "@claude second?")
        t = self.store.reply(t["id"], store.CLAUDE, "answer two")
        t = self.store.delete_message(t["id"], "Ann", first)
        self.assertEqual([m["text"] for m in t["messages"]], ["a note", "@claude second?", "answer two"])
        self.assertEqual([m["text"] for m in self.store.thread(t["id"])["messages"]], ["a note", "@claude second?", "answer two"])

    def test_deleting_the_only_question_and_its_answer_removes_the_thread(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude look")
        self.store.reply(t["id"], store.CLAUDE, "looked")
        t = self.store.delete_message(t["id"], "Ann", t["messages"][0]["id"])
        self.assertEqual((t["status"], t["removed_reason"]), ("removed", "deleted by its author"))

    def test_an_answer_to_two_requests_stays_while_one_of_them_does(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "ask", claude_chat=True)
        t = self.store.reply(t["id"], "Ann", "and also")
        t = self.store.reply(t["id"], store.CLAUDE, "both answered")
        t = self.store.delete_message(t["id"], "Ann", t["messages"][1]["id"])
        self.assertEqual([m["text"] for m in t["messages"]], ["ask", "both answered"])
        t = self.store.delete_message(t["id"], "Ann", t["messages"][0]["id"])
        self.assertEqual(t["status"], "removed")

    def test_a_fallback_answer_is_linked_and_deleted_with_its_message(self):
        from reviewdesk import agent
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "note")
        t = self.store.reply(t["id"], "Ann", "@claude do it")
        asked = t["messages"][-1]["id"]
        self.store.claim(t["id"], "working")
        t = self.store.reply(t["id"], store.CLAUDE, agent.failure({}, 1, "/tmp/x.log"))
        self.assertEqual(t["messages"][-1]["answers"], [asked])
        t = self.store.delete_message(t["id"], "Ann", asked)
        self.assertEqual([m["text"] for m in t["messages"]], ["note"])

    def test_legacy_answers_link_only_through_their_done_entry(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude one")
        t = self.store.reply(t["id"], store.CLAUDE, "answer one")
        t = self.store.reply(t["id"], "Ann", "@claude two")
        t = self.store.reply(t["id"], store.CLAUDE, "answer two")
        one, ans1, two, ans2 = [m["id"] for m in t["messages"]]
        raw = util.read_json(self.store._thread_path(t["id"]))     # as written before answers were linked
        for m in raw["messages"]:
            m.pop("answers", None)
        util.write_json(self.store._thread_path(t["id"]), raw)
        done = os.path.join(self.store._queue_dir("done"), "{}--{}.json".format(t["id"], two))
        util.write_json(done, dict(util.read_json(done), answer=None))   # its done entry names no answer
        self.assertEqual([m.get("answers") for m in self.store.thread(t["id"])["messages"]], [None, [one], None, None])
        t = self.store.delete_message(t["id"], "Ann", two)
        self.assertEqual([m["text"] for m in t["messages"]], ["@claude one", "answer one", "answer two"])
        t = self.store.delete_message(t["id"], "Ann", one)
        self.assertEqual([m["text"] for m in t["messages"]], ["answer two"])

    def test_deleting_a_claimed_request_is_refused(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude look")
        self.store.claim(t["id"], "looking")
        with self.assertRaises(store.Busy):
            self.store.delete_message(t["id"], "Ann", t["messages"][0]["id"])
        self.assertEqual(len(self.store.thread(t["id"])["messages"]), 1)

    def test_deleting_the_only_message_removes_the_thread(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "ask without mention", claude_chat=True)
        t = self.store.delete_message(t["id"], "Ann", t["messages"][0]["id"])
        stored = self.store.thread(t["id"])
        self.assertEqual((stored["status"], stored["removed_reason"]), ("removed", "deleted by its author"))
        self.assertEqual(self.store.queue(), [])

    def test_claim_marks_a_request_working_until_answered(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude ground this")
        self.assertEqual(self.store.requests()[t["id"]]["state"], "queued")
        entries = self.store.claim(t["id"], "  running citation\n grounding ")
        self.assertEqual(len(entries), 1)
        entry = self.store.queue()[0]
        self.assertEqual((entry["state"], entry["note"], entry["claimed_by"]), ("working", "running citation grounding", "Claude"))
        self.assertTrue(entry["claimed"])
        self.assertEqual(self.store.requests(), {t["id"]: {"state": "working", "time": entry["claimed"],
                                                          "note": "running citation grounding"}})
        self.store.reply(t["id"], store.CLAUDE, "Done.")
        self.assertEqual((self.store.queue(), self.store.requests()), ([], {}))
        self.assertEqual(self.store.queue("done")[0]["state"], "answered")   # not "working" once it is done

    def test_claim_needs_a_pending_request(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "no mention")
        with self.assertRaisesRegex(store.StoreError, "no pending request"):
            self.store.claim(t["id"])

    def test_stop_takes_a_working_and_a_queued_request_out_and_says_so(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude ground this")
        self.store.claim(t["id"], "on it")
        self.store.reply(t["id"], "Ann", "@claude and this")       # queued while it works
        thread = self.store.stop(t["id"], "Bob")
        self.assertEqual((self.store.queue(), self.store.requests()), ([], {}))
        done = self.store.queue("done")
        self.assertEqual([(e["state"], e["stopped_by"]) for e in done], [("stopped", "Bob")] * 2)
        note = thread["messages"][-1]
        self.assertEqual(note["author"], store.CLAUDE)
        self.assertTrue(note["text"].startswith("Stopped by Bob. Changes Claude already made to files stay"))
        self.assertEqual(set(note["answers"]), {m["id"] for m in thread["messages"][:2]})
        self.assertEqual(self.store.thread(t["id"])["messages"][-1], note)
        with self.assertRaisesRegex(store.NothingPending, "already finished"):   # nothing left to stop
            self.store.stop(t["id"], "Bob")
        with self.assertRaises(store.NothingPending):                          # nor to claim
            self.store.claim(t["id"])

    def test_stop_of_a_queued_request_and_after_an_answer(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude ground this")
        self.assertEqual(self.store.stop(t["id"], "Ann")["messages"][-1]["text"], "Stopped by Ann.")
        self.assertEqual(self.store.queue("done")[0]["state"], "stopped")
        self.store.reply(t["id"], "Ann", "@claude again")
        self.store.reply(t["id"], store.CLAUDE, "Done.")
        with self.assertRaises(store.NothingPending):
            self.store.stop(t["id"], "Ann")
        self.assertEqual(self.store.thread(t["id"])["messages"][-1]["text"], "Done.")

    def test_queue_claim_command_and_list_marks_working(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "n"}, "@claude check")
        other = self.store.add_thread("Ann", {"type": "plan", "node": "m"}, "@claude also")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--data", self.tmp.name, "queue", "claim", "demo", t["id"], "reading the proof"]), 0)
            self.assertEqual(cli.main(["--data", self.tmp.name, "queue", "list", "demo"]), 0)
        text = out.getvalue()
        self.assertIn("claimed 1 request(s) on {}: reading the proof".format(t["id"]), text)
        line = next(l for l in text.splitlines() if l.startswith("demo  " + t["id"]))
        self.assertIn("[working: reading the proof]", line)
        line = next(l for l in text.splitlines() if l.startswith("demo  " + other["id"]))
        self.assertNotIn("[working", line)
        self.assertIn("2 pending request(s)", text)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--data", self.tmp.name, "queue", "claim", "demo", "c-1-a"]), 1)


class DraftsTest(unittest.TestCase):
    """Drafts: a comment still being written, its author's only, never queued until posted."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = store.Store(self.tmp.name, "demo")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_draft_is_its_authors_only_and_in_no_list(self):
        d = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, " half a thought ")
        self.assertEqual((d["status"], d["messages"][0]["text"]), ("draft", "half a thought"))
        self.assertEqual([t["id"] for t in self.store.drafts("Ann")], [d["id"]])
        self.assertEqual(self.store.drafts("Bob"), [])
        self.assertEqual(self.store.threads(), [])       # no list, count, build mark or CLI sees it
        self.assertEqual(store.unit_status(self.store, ["plan:01-intro"])[0]["comments"], [])
        for call in (lambda: self.store.reply(d["id"], "Ann", "more"),
                     lambda: self.store.set_status(d["id"], "Ann", "open"),
                     lambda: self.store.delete_message(d["id"], "Ann", d["messages"][0]["id"])):
            with self.assertRaises(store.StoreError):
                call()
        for call in (lambda: self.store.edit_draft(d["id"], "Bob", "mine"),
                     lambda: self.store.submit_draft(d["id"], "Bob", "mine"),
                     lambda: self.store.discard_draft(d["id"], "Bob")):
            with self.assertRaises(store.NotYours):
                call()
        with self.assertRaises(store.StoreError):
            self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "  ")   # an empty box makes no draft

    def test_a_draft_mentioning_claude_is_queued_only_once_posted(self):
        d = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "@claude look")
        self.store.edit_draft(d["id"], "Ann", "@opus look here")
        self.assertEqual(self.store.queue(), [])
        chat = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "why?", claude_chat=True)
        self.assertEqual(self.store.queue(), [])
        t = self.store.submit_draft(d["id"], "Ann", "@opus look here, please")
        self.assertEqual((t["id"], t["status"], [m["text"] for m in t["messages"]]), (d["id"], "open", ["@opus look here, please"]))
        self.assertEqual([(e["thread"], e.get("model")) for e in self.store.queue()], [(d["id"], "opus")])
        self.assertEqual([x["id"] for x in self.store.threads()], [d["id"]])
        self.assertEqual([x["id"] for x in self.store.drafts("Ann")], [chat["id"]])
        self.store.submit_draft(chat["id"], "Ann", "why?")   # a Claude chat: queued without a mention
        self.assertEqual(len(self.store.queue()), 2)
        with self.assertRaises(store.StoreError):
            self.store.edit_draft(d["id"], "Ann", "again")   # posted: no draft any more

    def test_a_late_save_or_delete_after_a_post_changes_nothing(self):
        # the page's save (or delete of a box left empty) sent before the post arrives after it
        d = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "half")
        posted = self.store.submit_draft(d["id"], "Ann", "whole")
        with self.assertRaises(store.NoDraft) as caught:   # the server's 409, which the page drops
            self.store.edit_draft(d["id"], "Ann", "half more")
        self.assertNotIn(d["id"], str(caught.exception))   # said in the user's terms, no id
        self.store.discard_draft(d["id"], "Ann")
        self.assertEqual(self.store.thread(d["id"]), posted)
        gone = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "maybe")
        self.store.discard_draft(gone["id"], "Ann")
        self.store.discard_draft(gone["id"], "Ann")   # deleted twice: no error
        with self.assertRaises(store.NoDraft):
            self.store.edit_draft(gone["id"], "Ann", "maybe not")
        self.assertEqual(self.store.drafts("Ann"), [])

    def test_a_discarded_draft_leaves_nothing(self):
        d = self.store.add_draft("Ann", {"type": "hitl", "item": "h1"}, "maybe")
        self.store.discard_draft(d["id"], "Ann")
        self.assertEqual(self.store.drafts("Ann"), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "review", "demo", "comments", d["id"] + ".json")))

    def test_a_draft_added_as_an_angle_goes_with_the_same_call(self):
        d = self.store.add_draft("Ann", {"type": "plan", "node": "01-intro"}, "Open on the gap")
        other = self.store.add_draft("Bob", {"type": "plan", "node": "01-intro"}, "Bob's")
        with self.assertRaises(store.NotYours):   # someone else's draft: refused, nothing added
            self.store.propose_angle("plan:01-intro", "Ann", "Open on the gap", draft=other["id"])
        self.assertEqual(self.store.angles("plan:01-intro")["proposals"], [])
        record = self.store.propose_angle("plan:01-intro", "Ann", "Open on the gap", draft=d["id"])
        self.assertEqual([p["statement"] for p in record["proposals"]], ["Open on the gap"])
        self.assertEqual(self.store.drafts("Ann"), [])
        self.assertEqual([x["id"] for x in self.store.drafts("Bob")], [other["id"]])

    def test_a_drafts_anchor_follows_edits_and_goes_with_its_text(self):
        old = "a\nkeep \\cite{x} here\nb\n"
        self.store.put_blob(old)
        d = self.store.add_draft("Ann", anchor.make(old, "f.tex", 2, 2, "\\cite{x}", ch=5), "hm")
        new = "top\n" + old
        CommentsTest.edit(self, old, new, [[0, 0, "top\n"]])
        at = self.store.place(d, new)
        self.assertEqual((at["line"], at["status"]), (3, "moved"))
        stored = self.store.drafts("Ann")[0]
        self.assertEqual((stored["status"], stored["anchor"]["base"], stored["anchor"]["line"]), ("draft", anchor.text_id(new), 3))
        gone = new.replace("keep \\cite{x} here\n", "")
        CommentsTest.edit(self, new, gone, [[6, 18, ""]])
        self.assertEqual(self.store.place(stored, gone)["status"], "removed")
        self.assertEqual(self.store.drafts("Ann"), [])

    def test_delete_thread_only_when_every_message_is_yours_or_claudes(self):
        t = self.store.add_thread("Ann", {"type": "plan", "node": "01-intro"}, "@claude one")
        self.store.claim(t["id"], "on it")
        with self.assertRaises(store.Busy):
            self.store.delete_thread(t["id"], "Ann")
        self.store.reply(t["id"], store.CLAUDE, "done")
        self.store.reply(t["id"], "Ann", "@claude two")
        with self.assertRaises(store.NotYours):
            self.store.delete_thread(t["id"], "Bob")
        out = self.store.delete_thread(t["id"], "Ann")
        self.assertEqual((out["status"], out["removed_reason"]), ("removed", "deleted by its author"))
        self.assertEqual(self.store.queue(), [])
        self.assertEqual(sorted(e["state"] for e in self.store.queue("done")), ["answered", "deleted"])
        u = self.store.add_thread("Ann", {"type": "plan", "node": "01-intro"}, "mine")
        self.store.reply(u["id"], "Bob", "his")
        with self.assertRaises(store.NotYours):
            self.store.delete_thread(u["id"], "Ann")


class AnswerQuoteTest(unittest.TestCase):
    """`queue answer --quote [--place]`: Claude names the text it wrote; the comment goes on it, or the answer fails."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        project, _, self.top = helpers.make_project(self.tmp.name)
        self.path = os.path.join(project["latex_root"], "sec", "intro.tex")
        cfg = helpers.make_config(self.tmp.name, {"demo": project})
        self.base = ["--config", cfg.path, "queue", "answer", "demo"]
        self.store = store.Store(cfg.data_dir, "demo")
        text = helpers.INTRO
        self.store.put_blob(text)
        self.thread = self.store.add_thread("Ann", anchor.make(text, "sec/intro.tex", 3, 3, "First paragraph."),
                                            "@claude clean up my grammar.")["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def edited(self, *swaps, tail=""):
        """Replace each `old` of (old, new) in the file by `new` and record those edits, as one
        session entry, in the journal; `tail` is appended (an insertion at the end)."""
        from reviewdesk import journal
        text, ops = helpers.INTRO, []
        for old, new in swaps:
            ops.append([helpers.INTRO.index(old), len(old), new])
        if tail:
            ops.append([len(helpers.INTRO), 0, tail])
        new = journal.apply_ops(helpers.INTRO, ops)
        helpers.write(self.path, new)
        journal.Journal(self.store.data_dir, "demo").append(
            {"file": "sec/intro.tex", "before": anchor.text_id(text), "after": anchor.text_id(new),
             "ops": ops, "by": {"kind": "session", "thread": self.thread}})

    def answer(self, *options):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
                unittest.mock.patch("sys.stdin", io.StringIO("Done at sec/intro.tex:3.")):
            code = cli.main(self.base + [self.thread] + list(options) + ["-"])
        return code, err.getvalue()

    def test_the_comment_goes_on_the_quoted_new_text(self):
        self.edited(("First paragraph.", "The first paragraph, rewritten."))
        self.assertEqual(self.answer("--quote", "The first paragraph, rewritten."), (0, ""))
        thread = self.store.thread(self.thread)
        a = thread["anchor"]
        with open(self.path) as handle:
            text = handle.read()
        self.assertEqual((a["line"], a["orig_line"], a["base"], text[a["start"]:a["end"]]),
                         (3, 3, anchor.text_id(text), "The first paragraph, rewritten."))
        self.assertEqual(self.store.blob(a["base"]), text)
        self.assertEqual(self.store.place(thread, text)["status"], "exact")
        self.assertEqual((thread["messages"][-1]["author"], self.store.queue()), (store.CLAUDE, []))

    def test_place_names_new_lines_and_reopens_a_removed_thread(self):
        self.edited(("First paragraph.\n", ""), tail="A new paragraph\nin two lines.\n")
        with open(self.path) as handle:
            text = handle.read()
        self.assertEqual(self.store.place(self.store.thread(self.thread), text)["status"], "removed")
        code, _ = self.answer("--quote", "A new paragraph\nin two lines.", "--place", "sec/intro.tex:5-6")
        self.assertEqual(code, 0)
        thread = self.store.thread(self.thread)
        self.assertEqual((thread["status"], "removed_at" in thread, thread["anchor"]["line"], thread["anchor"]["end_line"]),
                         ("open", False, 5, 6))

    def test_a_quote_not_there_or_there_twice_fails_and_posts_nothing(self):
        self.edited(("First paragraph.", "One paragraph, one paragraph."))
        code, err = self.answer("--quote", "First paragraph.")
        self.assertEqual(code, 1)
        self.assertIn("does not occur verbatim on sec/intro.tex:3", err)
        code, err = self.answer("--quote", "paragraph")
        self.assertEqual(code, 1)
        self.assertIn("occurs 2 times", err)
        code, err = self.answer("--quote", "Second paragraph.", "--place", "sec/intro.tex:3")
        self.assertEqual(code, 1)
        thread = self.store.thread(self.thread)
        self.assertEqual((len(thread["messages"]), thread["anchor"]["quote"]), (1, "First paragraph."))
        self.assertEqual(len(self.store.queue()), 1)

    def test_refused_when_the_session_did_not_touch_the_comments_range(self):
        self.edited(("Second paragraph.", "The second paragraph, rewritten."))
        code, err = self.answer("--quote", "The second paragraph, rewritten.", "--place", "sec/intro.tex:5")
        self.assertEqual(code, 1)
        self.assertIn("stays where the reviewer put it", err)
        self.assertIn("without --quote/--place", err)
        self.assertEqual(self.untouched(), "First paragraph.")

    def test_refused_when_place_is_outside_the_inserted_text(self):
        self.edited(("First paragraph.", "The first paragraph, rewritten."))
        code, err = self.answer("--quote", "Second paragraph.", "--place", "sec/intro.tex:5")
        self.assertEqual(code, 1)
        self.assertEqual(self.untouched(), "First paragraph.")

    def untouched(self):
        thread = self.store.thread(self.thread)
        self.assertEqual((len(thread["messages"]), len(self.store.queue())), (1, 1))
        return thread["anchor"]["quote"]


class AnglesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = store.Store(self.tmp.name, "demo")

    def tearDown(self):
        self.tmp.cleanup()

    def test_propose_edit_choose(self):
        unit = "plan:02-kappa-c2"
        self.store.propose_angle(unit, "Claude", "Open with the  failure case,\nthen the fix", "1. case\n2. fix")
        record = self.store.propose_angle(unit, "Ann", "Start from the theorem")
        first, second = record["proposals"]
        self.assertEqual(first["statement"], "Open with the failure case, then the fix")
        self.assertEqual((first["author"], second["author"], record["choice"]), ("Claude", "Ann", None))
        record = self.store.choose_angle(unit, "Ann", second["id"])
        self.assertEqual((record["choice"]["proposal"], record["choice"]["author"]), (second["id"], "Ann"))
        self.assertTrue(record["choice"]["time"])
        record = self.store.edit_angle(unit, "Bob", first["id"], "Open with the failure case", "")
        self.assertEqual((record["proposals"][0]["statement"], record["proposals"][0]["edited_by"]),
                         ("Open with the failure case", "Bob"))
        self.assertEqual([e["event"] for e in record["history"]], ["propose", "propose", "choose", "edit"])
        self.assertEqual(record["history"][-1]["before"]["outline"], "1. case\n2. fix")
        self.assertIsNone(self.store.choose_angle(unit, "Ann", None)["choice"])
        self.assertEqual(list(self.store.angles()), [unit])

    def test_choices_json(self):
        record = self.store.propose_angle("plan:a", "Claude", "first", "o", ref="A1")
        self.store.propose_angle("plan:b", "Claude", "undecided")
        self.store.choose_angle("plan:a", "Ann", record["proposals"][0]["id"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--data", self.tmp.name, "angles", "choices", "demo", "--json"]), 0)
        row, = json.loads(out.getvalue())
        self.assertEqual(list(row), ["unit", "statement", "outline", "proposed_by", "chosen_by", "time",
                                     "proposal", "edited", "ref"])
        self.assertEqual((row["unit"], row["statement"], row["chosen_by"], row["edited"], row["ref"]),
                         ("plan:a", "first", "Ann", False, "A1"))

    def test_bad_input(self):
        with self.assertRaises(store.StoreError):
            self.store.propose_angle("no-kind", "Ann", "x")
        with self.assertRaises(store.StoreError):
            self.store.propose_angle("plan:n", "Ann", "  ")
        with self.assertRaises(store.StoreError):
            self.store.choose_angle("plan:n", "Ann", "a-missing")


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.auth = auth.Auth(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_login_and_identify(self):
        user, token = self.auth.login("Ann  Lee")
        self.assertEqual((user.id, user.name), ("ann-lee", "Ann Lee"))
        who = self.auth.identify("other=1; rd_session=" + token)
        self.assertEqual(who.name, "Ann Lee")
        self.assertIsNone(self.auth.identify("rd_session=forged"))
        self.assertIsNone(self.auth.identify(None))
        self.auth.logout("rd_session=" + token)
        self.assertIsNone(self.auth.identify("rd_session=" + token))

    def test_first_login_creates_the_reviewer_once(self):
        self.auth.login("Ann")
        self.auth.login("ann")
        self.assertEqual([u["name"] for u in self.auth.users()], ["Ann"])
        self.assertEqual(os.stat(self.auth.users_path).st_mode & 0o777, 0o600)
        _, token = self.auth.login("Ann")
        with open(self.auth.sessions_path) as handle:
            self.assertNotIn(token, handle.read())

    def test_bad_and_reserved_names(self):
        for name in ("", "  ", "a<b", "x" * 61, "Claude", " claude ", "System"):
            with self.assertRaises(auth.AuthError, msg=name):
                self.auth.login(name)
            with self.assertRaises(auth.AuthError, msg=name):
                self.auth.add_user(name)

    def test_removing_a_reviewer_ends_their_sessions(self):
        _, token = self.auth.login("Ann")
        self.auth.remove_user("ann")
        self.assertIsNone(self.auth.identify("rd_session=" + token))


def _count(path, times):
    for _ in range(times):
        with util.file_lock(path + ".lock"):
            util.write_json(path, util.read_json(path, 0) + 1)


def _add_users(data, prefix, times):
    accounts = auth.Auth(data)
    for i in range(times):
        accounts.add_user("{} {}".format(prefix, i))


class LockTest(unittest.TestCase):
    """file_lock keeps a read-modify-write whole across threads and processes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "n.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_both(self, start, target, args):
        workers = [start(target=target, args=args) for _ in range(2)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()

    def test_two_threads(self):
        self.run_both(threading.Thread, _count, (self.path, 200))
        self.assertEqual(util.read_json(self.path), 400)

    def test_two_processes(self):
        fork = multiprocessing.get_context("fork")
        self.run_both(fork.Process, _count, (self.path, 200))
        self.assertEqual(util.read_json(self.path), 400)

    def test_accounts_from_two_processes(self):
        fork = multiprocessing.get_context("fork")
        workers = [fork.Process(target=_add_users, args=(self.tmp.name, p, 30)) for p in ("Ann", "Bob")]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        self.assertEqual(len(auth.Auth(self.tmp.name).users()), 60)


if __name__ == "__main__":
    unittest.main()
