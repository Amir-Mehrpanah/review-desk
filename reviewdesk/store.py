"""What reviewers add: comment threads, angles, and the @claude queue.

Everything is a plain JSON file under <data>/review/<project>/:

    comments/<thread id>.json      one thread per file
                                   (a thread all of whose text was deleted is
                                   kept with status "removed", removed_at and
                                   removed_reason, and shown nowhere; a comment
                                   still being written is a thread with status
                                   "draft", its author's only: see Drafts below)
    blobs/<sha>                    a version of a source file a comment anchor
                                   was made against or last placed in (its
                                   `base`, anchor.py), by its git blob id
    angles/<unit>.json             proposals and the choice for one unit; a unit is
                                   plan:<plan node id>
    queue/claude/pending/<thread id>--<message id>.json
    queue/claude/done/...          the same file, moved once answered

A pending request is "queued" until Claude claims it (`claim`): the entry then
carries state "working", the claim time and a short note, until the answer
moves it to done/ with its final state ("answered"; or "withdrawn", "removed",
"deleted", "stopped" when it leaves unanswered). A reviewer's Stop (`stop`) takes
a thread's pending requests out of the queue, queued or working, and posts
"Stopped by NAME." in the thread; agent.py ends the session. Each request has its own state: an
answer closes the thread's claimed requests (all of its requests when none is
claimed), so one queued on the thread while a session works stays queued.
Every read-modify-write here holds the store's file lock, so several Claude
sessions (agent.py) and the server may write at once.

A thread with `claude_chat: true` (opened with "Ask Claude") queues every
reviewer message in it, with or without an @claude mention. A Claude chat
with `loop` ("angles" or "write") is a request of a plan node's Goal tab
(`ask_loop`): its first message is the desk's fixed request text.

Which model answers: @claude asks the claude CLI's own default model; @opus, @fable (the
mention -> model table: MODELS, or the project's "agent": {"models": {...}},
config.py) ask that model. Mentions are whole words, any case; the first one in
a message counts. The queued request and the thread record the mention as
`model` (absent for @claude); a message in a Claude chat without a mention
asks the model of the thread's last request. Claude's answer carries the
`model` of the request it answers.

A request without a mention (and, in a chat, without a model from its last
request) asks the reviewer's default model: settings/<reviewer>.json,
{"default_model": a name of the mention -> model table}; none or "default"
leaves the choice to the claude CLI (no --model).

A verdict on a hitl item (approve, revise) is a message with a `verdict`
field on the item's thread, queued for Claude like an @claude message;
"withdraw" takes it back (and out of the queue).

One file per thread keeps writes independent, so rsync or git can carry the
directory between machines without merge work. Callers pass the author; the
web server takes it from the session, the CLI from its own arguments.
"""
import logging
import os
import re
import tempfile

from . import anchor as anchor_mod
from . import journal as journal_mod
from . import util

log = logging.getLogger(__name__)
CLAUDE = "Claude"
MODELS = {"opus": "opus", "fable": "fable"}   # mention -> the claude CLI's --model value
ANCHOR_TYPES = ("source", "pdf", "plan", "hitl")
ACTIVITY = 50       # the steps a working request keeps (step, activity): its Details on the page
VERDICTS = ("approve", "revise", "withdraw")
DELETED = "deleted by its author"   # removed_reason of a thread its author deleted


class StoreError(Exception):
    pass


class NotYours(StoreError):
    """Only its author may do this (the server's 403)."""


class Busy(StoreError):
    """Claude has already claimed the request (the server's 409)."""


class NoDraft(StoreError):
    """The draft was posted or deleted already, e.g. a save the page sent just before
    its post arrives after it (the server's 409; the page drops a late save's)."""


class Gone(StoreError):
    """A thread, message or angle that is not there (deleted elsewhere, e.g. in
    another tab). str(): with its id, for the CLI; `page`: what the desk user is
    told and should do (the server's 409)."""

    def __init__(self, text, page):
        super().__init__(text)
        self.page = page


def _gone(thread_id):
    return Gone("no such thread: " + thread_id, "This comment was deleted, perhaps in another tab. "
                "Reload the page to see the comments as they are now.")


class NothingPending(StoreError):
    """The thread has no pending request (answered or stopped meanwhile; the server's 409)."""


def models_of(cfg, project):
    """The project's mention -> model table: MODELS, with the config's
    projects.<project>.agent.models over it. `cfg` may be None."""
    raw = ((cfg.raw.get("projects") or {}).get(project) or {}) if cfg else {}
    return dict(MODELS, **((raw.get("agent") or {}).get("models") or {}))


def mention(text, models=None):
    """The first @claude / @<model> mention in `text`: (True, model name or
    None for @claude), or (False, None) without one."""
    names = ["claude"] + sorted((models if models is not None else MODELS), key=len, reverse=True)
    found = re.search(r"(?<![\w@])@({})\b".format("|".join(re.escape(n) for n in names)), text or "", re.I)
    if not found:
        return False, None
    name = found.group(1).lower()
    return True, (None if name == "claude" else name)


class Store:
    def __init__(self, data_dir, project, models=None):
        """`models`: the mention -> model table (models_of); default MODELS."""
        self.data_dir = data_dir
        self.root = os.path.join(data_dir, "review", util.safe_name(project))
        self.project = project
        self.models = {k.lower(): v for k, v in (models if models is not None else MODELS).items()}

    def _locked(self):
        return util.file_lock(os.path.join(self.root, ".lock"))

    def commit_lock(self):
        """The project's save-and-commit lock: the file server.App.lock holds for
        the desk's Save and Commit, held by `queue commit` too, so one commit
        (or save) of the project's sources is made at a time."""
        return util.file_lock(os.path.join(self.root, ".commit.lock"))

    # ---- comments ----------------------------------------------------
    def _thread_path(self, thread_id):
        if not re.fullmatch(r"c-[0-9T]+-[0-9a-f]+", thread_id or ""):
            raise StoreError("bad thread id")
        return os.path.join(self.root, "comments", thread_id + ".json")

    def threads(self, drafts=False):
        """Every thread; drafts (status "draft", their author's only) only with `drafts`."""
        directory = os.path.join(self.root, "comments")
        out = []
        if os.path.isdir(directory):
            for name in sorted(os.listdir(directory)):
                if name.endswith(".json") and not name.startswith("."):
                    data = util.read_json(os.path.join(directory, name))
                    if data and (drafts or data.get("status") != "draft"):
                        out.append(data)
        done = self._done_names()
        for data in out:
            self._link_answers(data, done)
        return out

    def thread(self, thread_id, drafts=False):
        """A thread by id; a draft only with `drafts` (no reply, status or queue on a draft)."""
        data = util.read_json(self._thread_path(thread_id))
        if data is None or (data.get("status") == "draft" and not drafts):
            raise _gone(thread_id)
        return self._link_answers(data, self._done_names())

    def _live(self, thread_id):
        """The thread a reply, status or delete is on: not one deleted by its author (Gone)."""
        thread = self.thread(thread_id)
        if thread.get("removed_reason") == DELETED:
            raise _gone(thread_id)
        return thread

    def _done_names(self):
        directory = self._queue_dir("done")
        return sorted(os.listdir(directory)) if os.path.isdir(directory) else []

    def _link_answers(self, thread, done_names):
        """An answer posted before answers were linked (no `answers`) gets the
        messages whose done queue entry names it as their `answer`; one no entry
        names stays unlinked. -> the thread"""
        legacy = {m["id"]: m for m in thread["messages"] if m["author"] == CLAUDE and "answers" not in m}
        if not legacy:
            return thread
        for name in done_names:
            if name.startswith(thread["id"] + "--") and name.endswith(".json"):
                entry = util.read_json(os.path.join(self._queue_dir("done"), name)) or {}
                answer = legacy.get(entry.get("answer"))
                if answer is not None and entry.get("message"):
                    answer.setdefault("_linked", []).append(entry["message"])
        for answer in legacy.values():
            linked = answer.pop("_linked", None)
            if linked:
                answer["answers"] = linked
        return thread

    def add_thread(self, author, anchor, text, claude_chat=False):
        """A new thread. `claude_chat`: a chat with Claude, every reviewer
        message in it goes to Claude's queue without an @claude mention."""
        anchor = clean_anchor(anchor)
        text = _clean_text(text)
        with self._locked():
            return self._new_thread(author, anchor, text, claude_chat)

    def _new_thread(self, author, anchor, text, claude_chat, extra=None):
        thread = {
            "id": util.new_id("c"),
            "project": self.project,
            "status": "open",
            "author": author,
            "created": util.now(),
            "anchor": anchor,
            "messages": [],
        }
        if claude_chat:
            thread["claude_chat"] = True
        thread.update(extra or {})
        self._append(thread, author, text)
        return thread

    def redo_grounding(self, author, anchor, text, record_id):
        """Ask Claude to ground citation record `record_id` again: a Claude chat
        on `anchor` (its \\cite) whose thread carries `grounding: record_id`.
        While such an open chat has a request queued or being worked on, that
        thread is returned instead and nothing is queued. -> (thread, created)"""
        anchor = clean_anchor(anchor)
        text = _clean_text(text)
        record_id = str(record_id)
        with self._locked():
            pending = self.requests()
            for thread in self.threads():
                if (thread.get("grounding") == record_id and thread.get("claude_chat") and
                        thread["status"] == "open" and thread["id"] in pending):
                    return thread, False
            return self._new_thread(author, anchor, text, True, {"grounding": record_id}), True

    def ask_loop(self, author, node, text, kind):
        """A request of the Goal tab of plan node `node`: a Claude chat on the node whose
        thread carries `loop: kind` ("angles": propose angles; "write": run the
        write-paragraph loop) and the fixed request `text`. While such an open chat has
        a request queued or being worked on, that thread is returned and nothing is
        queued. Such threads are no feedback on the unit's angles (unit_status).
        -> (thread, created)"""
        anchor = clean_anchor({"type": "plan", "node": node})
        text = _clean_text(text)
        with self._locked():
            pending = self.requests()
            for thread in self.threads():
                if (thread.get("loop") == kind and thread["anchor"] == anchor and thread.get("claude_chat") and
                        thread["status"] == "open" and thread["id"] in pending):
                    return thread, False
            return self._new_thread(author, anchor, text, True, {"loop": kind}), True

    def reply(self, thread_id, author, text):
        text = _clean_text(text)
        with self._locked():
            thread = self._live(thread_id)
            self._append(thread, author, text)
        return thread

    def _append(self, thread, author, text, verdict=None):
        message = {"id": util.new_id("m"), "author": author, "time": util.now(), "text": text}
        if verdict:
            message["verdict"] = verdict
        mentioned, model = mention(text, self.models) if author != CLAUDE else (False, None)
        if author == CLAUDE:
            asked = [e for _, e in self._answered(thread["id"])]
            if asked and asked[-1].get("model"):
                message["model"] = asked[-1]["model"]
            if asked:
                message["answers"] = [e["message"] for e in asked]   # the requests this answer closes
        queued = verdict != "withdraw" and author != CLAUDE and bool(verdict or thread.get("claude_chat") or mentioned)
        if queued:
            if not mentioned and thread.get("claude_chat"):
                model = thread.get("model")     # a chat: the model of its last request
            if not mentioned and not model:
                model = self.default_model(author)   # default model
            thread.pop("model", None)
            if model:
                thread["model"] = model
        thread["messages"].append(message)
        thread["updated"] = message["time"]
        util.write_json(self._thread_path(thread["id"]), thread)
        if author == CLAUDE:
            self._queue_done(thread["id"], message["id"])
        elif verdict == "withdraw":
            self._queue_withdraw(thread["id"])
        elif queued:
            self._queue_add(thread, message, model)
        return message

    def verdict(self, author, item, verdict, text="", item_text=""):
        """Approve or revise hitl item `item` (revise needs feedback), or
        withdraw the last verdict. Goes on the item's latest thread (reopened),
        or a new one. -> the thread"""
        if verdict not in VERDICTS:
            raise StoreError("verdict must be one of " + ", ".join(VERDICTS))
        text = _clean_text(text or "", allow_empty=True)
        if verdict == "revise" and not text:
            raise StoreError("a revise verdict needs feedback")
        text = text or {"approve": "Approved.", "withdraw": "Verdict withdrawn."}.get(verdict, "")
        anchor = clean_anchor({"type": "hitl", "item": item, "text": item_text})
        with self._locked():
            mine = [t for t in self.threads() if t["anchor"].get("type") == "hitl" and t["anchor"].get("item") == anchor["item"]]
            if verdict == "withdraw" and not item_verdict(mine):
                raise StoreError("this item has no verdict to withdraw")
            if mine:
                thread = max(mine, key=lambda t: t.get("updated") or t["created"])
                thread["status"] = "open"
            else:
                thread = {"id": util.new_id("c"), "project": self.project, "status": "open", "author": author,
                          "created": util.now(), "anchor": anchor, "messages": []}
            self._append(thread, author, text, verdict)
        return thread

    # ---- drafts: a comment still being written -----------------------------
    # A draft is a thread file with status "draft" and one message, its author's text
    # so far. Only its author sees it (drafts(); threads() and thread() leave drafts
    # out, so no list, count, build mark, verdict or CLI sees one), it is never queued
    # for Claude, and place() moves its source anchor through edits as a comment's.
    # submit_draft makes it an open thread, queued as a new comment would be.
    def drafts(self, author):
        """`author`'s drafts."""
        return [t for t in self.threads(drafts=True) if t["status"] == "draft" and t["author"] == author]

    def add_draft(self, author, anchor, text, claude_chat=False):
        """A new draft on `anchor` (claude_chat: of an "Ask Claude" chat). -> the thread"""
        anchor = clean_anchor(anchor)
        text = _clean_text(text)
        now = util.now()
        thread = {"id": util.new_id("c"), "project": self.project, "status": "draft", "author": author,
                  "created": now, "updated": now, "anchor": anchor,
                  "messages": [{"id": util.new_id("m"), "author": author, "time": now, "text": text}]}
        if claude_chat:
            thread["claude_chat"] = True
        with self._locked():
            util.write_json(self._thread_path(thread["id"]), thread)
        return thread

    def _draft(self, thread_id, author):
        thread = util.read_json(self._thread_path(thread_id))
        if thread is None or thread.get("status") != "draft":
            raise NoDraft("this draft was posted or deleted already (perhaps in another tab): "
                          "reload the page to see the comments as they are now")
        if thread["author"] != author:
            raise NotYours("only its author can change a draft")
        return thread

    def edit_draft(self, thread_id, author, text):
        """The draft's text as its author has written it now. -> the thread"""
        text = _clean_text(text)
        with self._locked():
            thread = self._draft(thread_id, author)
            thread["messages"][0].update(text=text, time=util.now())
            thread["updated"] = thread["messages"][0]["time"]
            util.write_json(self._thread_path(thread_id), thread)
        return thread

    def submit_draft(self, thread_id, author, text):
        """Post the draft with `text`: an open thread, its message new (and queued for
        Claude when it mentions @claude, or in a Claude chat). -> the thread"""
        text = _clean_text(text)
        with self._locked():
            thread = self._draft(thread_id, author)
            thread.update(status="open", created=util.now(), messages=[])
            self._append(thread, author, text)
        return thread

    def discard_draft(self, thread_id, author):
        """Delete the draft: it was never a comment, so nothing of it is kept. One posted
        or deleted already (a late delete from the page) is left as it is."""
        with self._locked():
            try:
                self._draft(thread_id, author)
            except NoDraft:
                return
            os.unlink(self._thread_path(thread_id))

    def delete_thread(self, thread_id, author):
        """`author` deletes a whole thread, all of whose messages are theirs or Claude's:
        it is removed (status "removed", removed_reason "deleted by its author") and
        its pending requests leave the queue (marked deleted); a request Claude has
        claimed is refused (Busy). -> the thread"""
        with self._locked():
            thread = self._live(thread_id)
            if author == CLAUDE or any(m["author"] not in (author, CLAUDE) for m in thread["messages"]):
                raise NotYours("only a thread all of whose messages are yours can be deleted")
            pending = self._queue_dir("pending")
            mine = [(name, util.read_json(os.path.join(pending, name)) or {})
                    for name in (sorted(os.listdir(pending)) if os.path.isdir(pending) else [])
                    if name.startswith(thread_id + "--") and name.endswith(".json")]
            if any(entry.get("state") == "working" for _, entry in mine):
                raise Busy("Claude is already working on it")
            for name, entry in mine:
                self._to_done(name, entry, "deleted")
            thread.update(status="removed", removed_at=util.now(), removed_reason=DELETED)
            util.write_json(self._thread_path(thread_id), thread)
        return thread
    # ---- end drafts ------------------------------------------------------------

    # ---- default model: a reviewer's setting -------------------------------
    def _settings_path(self, author):
        return os.path.join(self.root, "settings", util.safe_name(author) + ".json")

    def default_model(self, author):
        """The model `author` asks without a mention: a name of self.models, or None (the CLI's own)."""
        return (util.read_json(self._settings_path(author)) or {}).get("default_model")

    def set_default_model(self, author, model):
        """Set it: a name of self.models, or None / "default" for the CLI's own. -> the name or None"""
        model = None if model in (None, "", "default") else str(model).lower()
        if model is not None and model not in self.models:
            raise StoreError("unknown model: {} (one of default, {})".format(model, ", ".join(sorted(self.models))))
        with self._locked():
            util.write_json(self._settings_path(author), {"default_model": model})
        return model
    # ---- end default model ---------------------------------------------------

    # ---- versions of source files (anchor bases) -----------------------
    def put_blob(self, text):
        """Keep `text` under its id (anchor.text_id). -> the id."""
        sha = anchor_mod.text_id(text)
        path = os.path.join(self.root, "blobs", sha)
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")   # one per writer (threads too)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        return sha

    def blob(self, sha):
        """The text kept under `sha`, or None."""
        if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
            return None
        try:
            with open(os.path.join(self.root, "blobs", sha), encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError:
            return None

    def journal(self):
        """The project's edit journal (journal.py)."""
        return journal_mod.Journal(self.data_dir, util.safe_name(self.project))

    def locate(self, thread, text):
        """Where a source comment is in `text`, the current text of its file, without storing
        anything. The anchor's range is carried from its base to `text` through the edit journal
        (journal.py): unchanged when the base is `text`, else mapped through the recorded edits.
        -> (at, rebased): anchor.relocate's, or ({"status": "removed", "reason"}, None) when all its
        text was deleted, or ({"status": "unplaced", "reason"}, None) when no recorded edits lead from
        its base to `text` (or it has no range): nothing is searched for, a warning is logged. A write the
        desk did not record is first journaled (Journal.reconcile), so the chain from the last recorded
        text holds; `text` must be the file's text now (a stale one is refused by reconcile)."""
        src = thread["anchor"]
        if "start" not in src or not src.get("base"):
            mapped = None
        elif src["base"] == anchor_mod.text_id(text):
            mapped = (int(src["start"]), int(src["end"]))
        else:
            log_ = self.journal()
            log_.reconcile(src["file"], text, base=src["base"])
            chain = log_.chain(src["file"], src["base"], anchor_mod.text_id(text))
            mapped = None if chain is None else journal_mod.map_through(int(src["start"]), int(src["end"]), chain)
        if mapped is None:
            log.warning("comment %s on %s: no recorded edits lead from the version it was made on to the "
                        "file now; it is unplaced", thread["id"], src.get("file"))
            return anchor_mod.unplaced(), None
        if mapped == journal_mod.DELETED:
            return anchor_mod.removed(), None
        return anchor_mod.relocate(text, src, *mapped)

    def session_rewrite(self, thread, text):
        """(touched, spans) of journal.session_rewrite for the thread's comment against `text`, the
        current text of its file, by the sessions of that thread; (False, []) when no recorded
        edits lead from the comment's base to `text`, or the comment has no range."""
        src = thread["anchor"]
        if "start" not in src or not src.get("base"):
            return False, []
        log_ = self.journal()
        log_.reconcile(src["file"], text, base=src["base"])
        chain = log_.chain(src["file"], src["base"], anchor_mod.text_id(text))
        if chain is None:
            return False, []
        return journal_mod.session_rewrite(int(src["start"]), int(src["end"]), chain, thread["id"])

    def place(self, thread, text):
        """locate, and store what it finds: the anchor rebased on `text` (kept as a blob; the thread
        in hand updated), so a read again starts from this version; a comment all of whose text was
        deleted removed, once: status "removed", removed_at, removed_reason; the file is kept, its
        @claude requests leave the queue. An unplaced comment is left as it is. -> thread["at"]"""
        target = src = thread["anchor"]
        at, rebased = self.locate(thread, text)
        if at["status"] == "removed":
            with self._locked():
                stored = self.thread(thread["id"], drafts=True)
                if stored["anchor"] == target and stored["status"] != "removed":   # nobody changed it meanwhile
                    stored.update(status="removed", removed_at=util.now(), removed_reason=at["reason"])
                    util.write_json(self._thread_path(thread["id"]), stored)
                    self._queue_drop(thread["id"])
                thread.update(stored)
        elif rebased is not None:
            self.put_blob(text)
            with self._locked():
                stored = self.thread(thread["id"], drafts=True)
                if stored["anchor"].get("base") == src.get("base"):   # nobody rebased it meanwhile
                    stored["anchor"] = clean_anchor(rebased)
                    util.write_json(self._thread_path(thread["id"]), stored)
                thread["anchor"] = stored["anchor"]
        return at

    def reanchor(self, thread_id, text, new):
        """Put a source comment on
        `new` (an anchor in `text`, anchor.place_quote): the text Claude just
        wrote in answer to the thread. `text` is kept as the new base. A thread
        removed meanwhile is open again. -> the thread"""
        self.put_blob(text)
        with self._locked():
            thread = self.thread(thread_id)
            target = thread["anchor"]
            if target.get("type") == "source":
                thread["anchor"] = clean_anchor(new)
            else:
                raise StoreError("thread {} is not on source text".format(thread_id))
            if thread["status"] == "removed":
                thread["status"] = "open"
                thread.pop("removed_at", None)
                thread.pop("removed_reason", None)
            util.write_json(self._thread_path(thread_id), thread)
        return thread

    def delete_message(self, thread_id, author, message_id):
        """`author` deletes their own message, and Claude's answers to it (the
        messages whose `answers` names it and no other message still in the
        thread). Its pending request leaves the queue (to done/, marked
        deleted); a request Claude has claimed is refused (Busy). Nothing left:
        the thread is removed (status "removed", removed_reason "deleted by its
        author"). -> the thread"""
        with self._locked():
            thread = self._live(thread_id)
            message = next((m for m in thread["messages"] if m["id"] == message_id), None)
            if message is None:
                raise Gone("no such message: {}".format(message_id), "This message was deleted, perhaps in "
                           "another tab. Reload the page to see the comments as they are now.")
            if message["author"] != author or author == CLAUDE:
                raise NotYours("only its author can delete a message")
            name = "{}--{}.json".format(thread_id, message_id)
            pending = os.path.join(self._queue_dir("pending"), name)
            entry = util.read_json(pending) if os.path.exists(pending) else None
            if entry and entry.get("state") == "working":
                raise Busy("Claude is already working on it")
            if entry:
                self._to_done(name, entry, "deleted")
            gone = {message_id} | answers_to(thread, message_id)
            if all(m["id"] in gone for m in thread["messages"]):
                thread.update(status="removed", removed_at=util.now(), removed_reason=DELETED)
                self._queue_drop(thread_id)
            else:
                thread["messages"] = [m for m in thread["messages"] if m["id"] not in gone]
                thread["updated"] = util.now()
            util.write_json(self._thread_path(thread_id), thread)
        return thread

    def set_status(self, thread_id, author, status):
        if status not in ("open", "resolved"):
            raise StoreError("status must be open or resolved")
        with self._locked():
            thread = self._live(thread_id)
            thread["status"] = status
            thread["status_by"] = author
            thread["status_time"] = util.now()
            thread["updated"] = thread["status_time"]
            util.write_json(self._thread_path(thread_id), thread)
        return thread

    # ---- the @claude queue -------------------------------------------
    def _queue_dir(self, state):
        return os.path.join(self.root, "queue", "claude", state)

    def _queue_add(self, thread, message, model=None):
        entry = {
            "project": self.project,
            "thread": thread["id"],
            "message": message["id"],
            "asked_by": message["author"],
            "time": message["time"],
            "text": message["text"],
            "anchor": thread["anchor"],
        }
        if message.get("verdict"):
            entry["verdict"] = message["verdict"]
        if model:
            entry["model"] = model
        name = "{}--{}.json".format(thread["id"], message["id"])
        util.write_json(os.path.join(self._queue_dir("pending"), name), entry)

    def _queue_withdraw(self, thread_id):
        """A withdrawn verdict: its pending request leaves the queue (to done/, marked)."""
        pending = self._queue_dir("pending")
        if not os.path.isdir(pending):
            return
        for name in sorted(os.listdir(pending)):
            if name.startswith(thread_id + "--") and name.endswith(".json"):
                entry = util.read_json(os.path.join(pending, name)) or {}
                if not entry.get("verdict"):
                    continue
                self._to_done(name, entry, "withdrawn")

    def _queue_drop(self, thread_id):
        """A removed thread (its text is gone): its pending requests leave the queue (to done/, marked)."""
        pending = self._queue_dir("pending")
        if not os.path.isdir(pending):
            return
        for name in sorted(os.listdir(pending)):
            if name.startswith(thread_id + "--") and name.endswith(".json"):
                entry = util.read_json(os.path.join(pending, name)) or {}
                self._to_done(name, entry, "removed")

    def _answered(self, thread_id):
        """The pending requests an answer on the thread closes: the ones being
        worked on (claimed) when there are any, else all of the thread's. A
        request queued while a session works on the thread stays queued for
        the next session. -> [(file name, entry)]"""
        pending = self._queue_dir("pending")
        if not os.path.isdir(pending):
            return []
        mine = []
        for name in sorted(os.listdir(pending)):
            if name.startswith(thread_id + "--") and name.endswith(".json"):
                mine.append((name, util.read_json(os.path.join(pending, name)) or {}))
        working = [(name, entry) for name, entry in mine if entry.get("state") == "working"]
        return working or mine

    def _queue_done(self, thread_id, answer_id):
        for name, entry in self._answered(thread_id):
            entry["answer"] = answer_id
            self._to_done(name, entry, "answered")

    def _to_done(self, name, entry, how):
        """Pending entry `name` leaves the queue: to done/, its `state` the final one
        (answered, withdrawn, removed, deleted or stopped; no longer "working") and `how` its time."""
        entry[how] = util.now()
        entry["state"] = how
        util.write_json(os.path.join(self._queue_dir("done"), name), entry)
        os.unlink(os.path.join(self._queue_dir("pending"), name))

    def claim(self, thread_id, note="", by=CLAUDE):
        """Mark the thread's pending requests as being worked on. -> the entries"""
        note = " ".join((note or "").split())[:200]
        pending = self._queue_dir("pending")
        claimed = []
        with self._locked():
            if os.path.isdir(pending):
                for name in sorted(os.listdir(pending)):
                    if name.startswith(thread_id + "--") and name.endswith(".json"):
                        path = os.path.join(pending, name)
                        entry = util.read_json(path) or {}
                        entry.update(state="working", claimed=util.now(), claimed_by=by, note=note)
                        for key in ("step", "step_time", "activity"):
                            entry.pop(key, None)
                        util.write_json(path, entry)
                        claimed.append(entry)
        if not claimed:
            raise NothingPending("no pending request on thread " + thread_id)
        return claimed

    def stop(self, thread_id, by):
        """`by` stops the thread's pending requests, queued or being worked on: they
        leave the queue (to done/, state "stopped", stopped_by) and a short message
        says so in the thread, as an answer to them (so it goes with them when their
        message is deleted). Changes a session already made to files stay. Ending
        the session itself is agent.py's (Agent.stop). None pending (answered or
        stopped meanwhile): NothingPending. -> the thread"""
        with self._locked():
            thread = self.thread(thread_id)
            pending = self._queue_dir("pending")
            mine = [(name, util.read_json(os.path.join(pending, name)) or {})
                    for name in (sorted(os.listdir(pending)) if os.path.isdir(pending) else [])
                    if name.startswith(thread_id + "--") and name.endswith(".json")]
            if not mine:
                raise NothingPending("Claude's request on this thread has already finished")
            working = any(entry.get("state") == "working" for _, entry in mine)
            for name, entry in mine:
                entry["stopped_by"] = by
                self._to_done(name, entry, "stopped")
            text = "Stopped by {}.".format(by)
            if working:
                text += " Changes Claude already made to files stay; Discard them in the changes view if unwanted."
            message = self._append(thread, CLAUDE, text)
            message["answers"] = [entry["message"] for _, entry in mine if entry.get("message")]
            util.write_json(self._thread_path(thread_id), thread)
        return thread

    def step(self, thread_id, messages, text):
        """Record what the session working on the thread's requests is doing now: `text`,
        one line, started now, on those of `messages` (request message ids) that are
        still pending and being worked on (one answered meanwhile is left alone); it is
        also the newest of the request's `activity`, its last ACTIVITY steps."""
        text = " ".join((text or "").split())
        pending = self._queue_dir("pending")
        with self._locked():
            now = util.now()
            for message in messages:
                path = os.path.join(pending, "{}--{}.json".format(thread_id, message))
                entry = util.read_json(path) if os.path.isfile(path) else None
                if entry and entry.get("state") == "working":
                    activity = (entry.get("activity") or []) + [{"time": now, "text": text}]
                    entry.update(step=text, step_time=now, activity=activity[-ACTIVITY:])
                    util.write_json(path, entry)

    def activity(self, thread_id):
        """The steps of the session working on the thread's requests, oldest first
        ([{time, text}], at most ACTIVITY); [] when none works on it now."""
        for entry in self.queue():
            if entry["thread"] == thread_id and entry.get("state") == "working":
                return entry.get("activity") or []
        return []

    def requests(self):
        """Thread id -> the state of its pending request: {state, time, note}, and for one
        being worked on the session's latest step when it reported one: {step, step_time}."""
        out = {}
        for entry in self.queue():
            if entry.get("state") == "working":
                out[entry["thread"]] = {"state": "working", "time": entry.get("claimed"), "note": entry.get("note", "")}
                if entry.get("step"):
                    out[entry["thread"]].update(step=entry["step"], step_time=entry.get("step_time"))
            else:
                out.setdefault(entry["thread"], {"state": "queued", "time": entry["time"], "note": ""})
        return out

    def queue(self, state="pending"):
        directory = self._queue_dir(state)
        out = []
        if os.path.isdir(directory):
            for name in sorted(os.listdir(directory)):
                if name.endswith(".json") and not name.startswith("."):
                    entry = util.read_json(os.path.join(directory, name))
                    if entry:
                        out.append(entry)
        return out

    # ---- angles ------------------------------------------------------
    def _angle_path(self, unit):
        if not re.fullmatch(r"[a-z]+:[\w.:-]+", unit or ""):
            raise StoreError("bad unit: expected kind:id, e.g. plan:02-kappa-c2-background")
        return os.path.join(self.root, "angles", util.safe_name(unit.replace(":", "__")) + ".json")

    def angles(self, unit=None):
        """One unit's record, or {unit: record} for all units."""
        if unit is not None:
            return util.read_json(self._angle_path(unit)) or {
                "unit": unit, "proposals": [], "choice": None, "history": []}
        directory = os.path.join(self.root, "angles")
        out = {}
        if os.path.isdir(directory):
            for name in sorted(os.listdir(directory)):
                if name.endswith(".json") and not name.startswith("."):
                    record = util.read_json(os.path.join(directory, name))
                    if record:
                        out[record["unit"]] = record
        return out

    def propose_angle(self, unit, author, statement, outline="", round=None, rank=None, ref=None, draft=None):
        """`round`, `rank` and `ref` come from a writing workflow: the angle
        round it belongs to, its rank in that round, and its id in the node's goal data.
        `draft`: the id of `author`'s draft the statement was written in ("Add as angle"),
        deleted under the same lock as the angle is added, so no reader sees both."""
        statement = _one_line(statement)
        meta = {}
        for key, value in (("round", round), ("rank", rank)):
            if value is not None:
                try:
                    meta[key] = int(value)
                except (TypeError, ValueError):
                    raise StoreError("{} must be a whole number".format(key))
                if meta[key] < 1:
                    raise StoreError("{} must be 1 or more".format(key))
        if ref is not None and str(ref).strip():
            meta["ref"] = str(ref).strip()[:60]
        with self._locked():
            if draft is not None:
                self._draft(draft, author)   # theirs and a draft, or refused before anything is written
            record = self.angles(unit)
            proposal = {"id": util.new_id("a"), "statement": statement,
                        "outline": _clean_text(outline, allow_empty=True),
                        "author": author, "created": util.now()}
            proposal.update(meta)
            record["proposals"].append(proposal)
            record["history"].append({"event": "propose", "proposal": proposal["id"],
                                      "author": author, "time": proposal["created"]})
            util.write_json(self._angle_path(unit), record)
            if draft is not None:
                os.unlink(self._thread_path(draft))
        return record

    def edit_angle(self, unit, author, proposal_id, statement, outline=""):
        statement = _one_line(statement)
        with self._locked():
            record = self.angles(unit)
            proposal = _find(record, proposal_id)
            before = {"statement": proposal["statement"], "outline": proposal.get("outline", "")}
            proposal["statement"] = statement
            proposal["outline"] = _clean_text(outline, allow_empty=True)
            proposal["edited_by"] = author
            proposal["edited"] = util.now()
            record["history"].append({"event": "edit", "proposal": proposal_id, "author": author,
                                      "time": proposal["edited"], "before": before})
            util.write_json(self._angle_path(unit), record)
        return record

    def choose_angle(self, unit, author, proposal_id):
        """Record the choice; proposal_id None clears it."""
        with self._locked():
            record = self.angles(unit)
            if proposal_id is not None:
                _find(record, proposal_id)
                record["choice"] = {"proposal": proposal_id, "author": author, "time": util.now()}
            else:
                record["choice"] = None
            record["history"].append({"event": "choose", "proposal": proposal_id,
                                      "author": author, "time": util.now()})
            util.write_json(self._angle_path(unit), record)
        return record


def answers_to(thread, message_id):
    """The ids of Claude's answers to `message_id`: the answers whose `answers`
    names it and no other message still in the thread."""
    there = {m["id"] for m in thread["messages"]} - {message_id}
    return {m["id"] for m in thread["messages"] if m["author"] == CLAUDE
            and message_id in (m.get("answers") or []) and not there & set(m["answers"])}


def item_verdict(threads):
    """The standing verdict of a hitl item from its threads: the last verdict
    message, {verdict, author, time, text, answered}, or None (none given, or
    withdrawn). `answered`: Claude has replied since (a revise was acted on)."""
    messages = sorted((m for t in threads for m in t["messages"]), key=lambda m: m["time"])
    last = None
    for m in messages:
        if m.get("verdict"):
            last = dict(m, answered=False)
        elif last and m["author"] == CLAUDE:
            last["answered"] = True
    if not last or last["verdict"] == "withdraw":
        return None
    return {k: last[k] for k in ("verdict", "author", "time", "text", "answered")}


def anchor_unit(anchor):
    """The angle unit a plan anchor belongs to, else None."""
    if anchor.get("type") == "plan":
        return "plan:" + anchor["node"]
    return None


def unit_status(st, units):
    """What a writing workflow reads back for each unit: whether an angle is
    chosen (and which, as it now reads), and the open comment threads on the
    unit with the messages of authors other than Claude (not the Goal tab's
    requests to Claude, threads with `loop`).

    -> [{unit, chosen, proposal, statement, outline, proposed_by, chosen_by,
         time, edited, ref, round, comments: [{id, author, text}]}]"""
    threads = [t for t in st.threads() if t["status"] == "open"]
    out = []
    for unit in units:
        record = st.angles(unit)
        row = {"unit": unit, "chosen": False}
        choice = record.get("choice")
        proposal = next((p for p in record["proposals"] if choice and p["id"] == choice["proposal"]), None)
        if proposal:
            row.update({"chosen": True, "proposal": proposal["id"], "statement": proposal["statement"],
                        "outline": proposal.get("outline", ""), "proposed_by": proposal["author"],
                        "chosen_by": choice["author"], "time": choice["time"],
                        "edited": bool(proposal.get("edited_by"))})
            for key in ("ref", "round"):
                if key in proposal:
                    row[key] = proposal[key]
        row["comments"] = []
        for thread in threads:
            if anchor_unit(thread["anchor"]) != unit or thread.get("loop"):
                continue
            said = [m for m in thread["messages"] if m["author"] != CLAUDE]
            if said:
                row["comments"].append({"id": thread["id"], "author": said[0]["author"],
                                        "text": "\n\n".join(m["text"] for m in said)})
        out.append(row)
    return out


def _find(record, proposal_id):
    for proposal in record["proposals"]:
        if proposal["id"] == proposal_id:
            return proposal
    raise Gone("no such angle: {}".format(proposal_id), "This angle was deleted, perhaps in another tab. "
               "Reload the page to see the angles as they are now.")


def _clean_text(text, allow_empty=False, limit=20000):
    if not isinstance(text, str):
        raise StoreError("text must be a string")
    text = text.replace("\r\n", "\n").strip()
    if not text and not allow_empty:
        raise StoreError("text is empty")
    if len(text) > limit:
        raise StoreError("text is too long")
    return text


def _one_line(text):
    text = " ".join(_clean_text(text, limit=1000).split())
    return text


def clean_anchor(anchor):
    """Keep only the known fields of an anchor, with the right types."""
    if not isinstance(anchor, dict) or anchor.get("type") not in ANCHOR_TYPES:
        raise StoreError("anchor.type must be one of " + ", ".join(ANCHOR_TYPES))
    kind = anchor["type"]
    try:
        if kind == "source":
            out = {"type": "source", "file": str(anchor["file"])[:400],
                   "line": int(anchor["line"]), "end_line": int(anchor.get("end_line") or anchor["line"]),
                   "quote": str(anchor.get("quote", ""))[:1000],
                   "before": str(anchor.get("before", ""))[:200],
                   "after": str(anchor.get("after", ""))[:200]}
            if anchor.get("base"):   # the version it was made against (anchor.py), set by the server
                if not re.fullmatch(r"[0-9a-f]{40}", str(anchor["base"])):
                    raise StoreError("anchor.base must be a blob id")
                out.update(base=str(anchor["base"]), start=int(anchor["start"]), end=int(anchor["end"]))
                if anchor.get("orig_line"):
                    out["orig_line"] = int(anchor["orig_line"])
            return out
        if kind == "pdf":
            out = {"type": "pdf", "page": int(anchor["page"]),
                   "x": round(float(anchor["x"]), 1), "y": round(float(anchor["y"]), 1),
                   "bundle": str(anchor.get("bundle", ""))[:80],
                   "quote": str(anchor.get("quote") or "")[:1000]}   # an older comment on a PDF spot: shown there only
            return out
        if kind == "plan":
            return {"type": "plan", "node": str(anchor["node"])[:300]}
        return {"type": "hitl", "item": str(anchor["item"])[:40],
                "text": str(anchor.get("text", ""))[:300]}
    except (KeyError, TypeError, ValueError):
        raise StoreError("anchor of type {} is missing a field".format(kind))


def describe_anchor(anchor):
    kind = anchor.get("type")
    if kind == "source":
        lines = str(anchor["line"])
        if anchor.get("end_line", anchor["line"]) != anchor["line"]:
            lines += "-{}".format(anchor["end_line"])
        return "{}:{}".format(anchor["file"], lines)
    if kind == "pdf":
        return "PDF p{}".format(anchor["page"])
    if kind == "plan":
        return "plan {}".format(anchor["node"])
    if kind == "hitl":
        return "hitl {}".format(anchor["item"])
    return "?"
