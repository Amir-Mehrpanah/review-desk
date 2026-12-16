"""The comments pane as HTML, rendered here and swapped into the page by htmx
(static/vendor/htmx): the comments list (with the threads as JSON for the editor
marks and PDF pins), one thread's detail, and the composer of a new comment or a
draft. Every button and form of these posts to the server with htmx, which answers
with the fragments to put in place (server.py ui_*), so the page shows exactly
the server's state after each action. Standard library only."""
import datetime
import hashlib
import html
import json

from . import store

CLAUDE = store.CLAUDE
ETAG_TOKEN = "@@etag@@"

_svg = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false">'
RESOLVE = _svg + ('<path fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" '
                  'stroke-linejoin="round" d="M5 12.5l4.5 4.5L19 7.5"/></svg>')
REOPEN = _svg + ('<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
                 'stroke-linejoin="round" d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3M4.5 4v4h4"/></svg>')
TRASH = _svg + ('<path fill="currentColor" d="M9 3h6l1 2h4v2H4V5h4zM6 9h12l-1 12H7zm4 2v8h1.5v-8zm2.5 0v8H14v-8z"/>'
                '</svg>')
# the glyphs of selcomment.js: a draft's outline comment, the sparkles of a chat with Claude
OUTLINE = ('<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">'
           '<path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M4 3h16a2 2 0 0 1 2 '
           '2v11a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path stroke="currentColor" '
           'stroke-width="1.8" stroke-linecap="round" d="M12 7v7M8.5 10.5h7"/></svg>')
SPARKLES = ('<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path '
            'fill="currentColor" d="M10 5Q10 13 18 13Q10 13 10 21Q10 13 2 13Q10 13 10 5ZM18.5 1Q18.5 5 22.5 5Q18.5 5 '
            '18.5 9Q18.5 5 14.5 5Q18.5 5 18.5 1ZM19.5 16Q19.5 18.5 22 18.5Q19.5 18.5 19.5 21Q19.5 18.5 17 18.5Q19.5 '
            '18.5 19.5 16Z"/></svg>')
VERDICT_LABEL = {"approve": "Approved", "revise": "Revise requested", "withdraw": "Verdict withdrawn"}
COMPOSER_LABEL = {"source": "Comment on these lines", "plan": "Comment on this node", "hitl": "Comment on this item"}
PLACEHOLDER = "Select a plan node, an item to decide, or a comment."


def esc(text):
    return html.escape("" if text is None else str(text), quote=True)


def attrs(**kw):
    """HTML attributes: a trailing _ is dropped (class_), other _ become -; None and False
    leave the attribute out, True gives a bare one."""
    out = []
    for key, value in kw.items():
        if value is None or value is False:
            continue
        name = key.rstrip("_").replace("_", "-")
        out.append(" " + name if value is True else ' {}="{}"'.format(name, esc(value)))
    return "".join(out)


def json_attr(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def json_script(element_id, data, stamp=None):
    """Data for the page's own code in a <script type="application/json"> (never run)."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return '<script type="application/json"{}>{}</script>'.format(attrs(id=element_id, data_stamp=stamp), text)


def when(iso):
    """An ISO UTC time as local "YYYY-MM-DD HH:MM", as the page showed it."""
    try:
        moment = datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return iso or ""
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def clock(iso):
    try:
        moment = datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None
    return moment.astimezone().strftime("%H:%M:%S")


def ago(iso, now=None):
    """How long ago: "12 s ago", "3 min ago", "1 h 5 min ago" (the page ticks it on)."""
    try:
        moment = datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return ""
    s = max(0, int(((now or datetime.datetime.now(datetime.timezone.utc)) - moment).total_seconds()))
    if s < 60:
        return "{} s ago".format(s)
    if s < 3600:
        return "{} min ago".format(s // 60)
    return "{} h {} min ago".format(s // 3600, s // 60 % 60)


def model_name(model):
    return model[0].upper() + model[1:] if model else "Claude's default model"


class Ctx:
    """What the fragments need besides the threads: the project, the reviewer, the plan
    node titles and hitl items (anchor labels), the bundle id, the reviewer's default
    model, and the poll interval in ms."""

    def __init__(self, project, user, titles=None, hitl=None, bundle_id=None, default_model=None, poll=4000, reads=None):
        self.project = project
        self.user = user
        self.titles = titles or {}
        self.hitl = {i["id"]: i for i in (hitl or [])}
        self.bundle_id = bundle_id
        self.default_model = default_model
        self.poll = poll
        self.reads = reads or {}   # thread id -> id of the last message the viewer saw (viewstate.mark_read)

    def url(self, *parts):
        return "/api/p/{}/ui/{}".format(self.project, "/".join(parts))


def anchor_label(anchor, ctx):
    kind = anchor.get("type")
    if kind == "source":
        end = anchor.get("end_line") or anchor.get("line")
        return "{}:{}{}".format(anchor.get("file"), anchor.get("line"), "-{}".format(end) if end > anchor["line"] else "")
    if kind == "pdf":
        return "PDF p{}".format(anchor.get("page"))
    if kind == "plan":
        return "Plan: {}".format(ctx.titles.get(anchor.get("node")) or anchor.get("node"))
    if kind == "hitl":
        item = ctx.hitl.get(anchor.get("item"))
        return "To decide {}".format(item["text"][:40] if item and item.get("plain") else anchor.get("item"))
    return "?"


SPINNER = '<span class="spinner" role="img" aria-label="Claude is working" title="Claude is working"></span>'


def request_label(request):
    if request["state"] == "working":
        return "Claude is working…" + (" " + request["note"] if request.get("note") else "") + \
            (" — " + request["step"] if request.get("step") else "")
    return "queued — waiting for Claude"


def unread(thread, user, reads):
    """The unread replies of `thread` for `user`: its messages not by the user after the one
    the user last saw (`reads`: thread id -> message id), or after the user's own first
    message when the thread was never opened."""
    messages = thread["messages"]
    ids = [m["id"] for m in messages]
    seen = reads.get(thread["id"])
    if seen in ids:
        start = ids.index(seen) + 1
    else:
        start = next((i + 1 for i, m in enumerate(messages) if m["author"] == user), len(messages))
    return sum(1 for m in messages[start:] if m["author"] != user)


def comment_chip(threads, ctx):
    """The unread replies over the open `threads` for the viewer (ctx.user), yellow; blue while
    Claude works on a request in one of them, then a spinner after the count (alone when none is unread); "" otherwise."""
    mine = [t for t in threads if t["status"] == "open"]
    count = sum(unread(t, ctx.user, ctx.reads) for t in mine)
    working = any((t.get("request") or {}).get("state") == "working" for t in mine)
    if not count and not working:
        return ""
    return '<span{}>{}</span>'.format(
        attrs(class_="chip note" + (" working" if working else ""),
              title="Claude is working" if working else "{} unread repl{}".format(count, "y" if count == 1 else "ies")),
        "{}{}".format(count or "", SPINNER if working else ""))


def badge():
    return '<span class="claude-badge" title="Chat with Claude" role="img" aria-label="Chat with Claude">{}</span>'.format(SPARKLES)


def draft_icon():
    return '<span class="draft-icon" title="Draft comment" role="img" aria-label="Draft comment">{}</span>'.format(OUTLINE)


def quote_block(quote):
    if not quote:
        return ""
    return "<blockquote>{}</blockquote>".format(esc(quote[:400] + " …" if len(quote) > 400 else quote))


def listed(thread, open_only):
    return thread["status"] in ("open", "draft") or not open_only


def confirm(cls, ident, summary, question, action, cancel_label="Cancel", yes="Delete"):
    """A question asked in place before an action: a <details> whose summary is the button
    (Esc or Cancel closes it, and it stays open across a swap: main.js), `action` the
    attributes of its confirming button."""
    return ('<details class="confirm {cls}" id="{ident}">{summary}<div class="msg-confirm {box}" role="group"{label}>'
            '<span>{q}</span><button type="button" class="danger"{action}>{yes}</button>'
            '<button type="button" class="cancel">{cancel}</button></div></details>').format(
        cls=cls, ident=esc(ident), summary=summary, box="row-confirm" if cls == "row-del" else "request-confirm" if cls == "stop-confirm" else "",
        label=attrs(aria_label=question), q=esc(question), action=action, yes=esc(yes), cancel=esc(cancel_label))


def post(ctx, *parts, vals=None):
    """The attributes of a button that posts to /ui/...: htmx swaps what comes back (out of
    band), and the button is disabled while its request runs."""
    return attrs(hx_post=ctx.url(*parts), hx_vals=json_attr(vals) if vals else None, hx_swap="none",
                 hx_disabled_elt="this")


def mine(thread, user):
    return bool(user) and all(m["author"] in (user, CLAUDE) for m in thread["messages"])


# ---- the comments list -----------------------------------------------------------
BRIEF = 120   # characters of a thread's first message in its row and in the marks' data


def brief(text):
    text = " ".join((text or "").split())
    return text[:BRIEF] + "…" if len(text) > BRIEF else text


MARK_ANCHOR = ("type", "file", "line", "end_line", "ch", "end_ch", "page", "x", "y", "node", "item")   # what marks and pins use


def mark_data(t):
    """What the editor marks, PDF pins and the page's own code need of a thread: no messages
    (its detail is fetched when it is opened: ui/thread/ID), only its first author and a
    brief of its first message (a pin's label), and how many messages it has."""
    first = t["messages"][0] if t["messages"] else {"author": "", "text": ""}
    out = {"id": t["id"], "status": t["status"], "updated": t.get("updated") or t.get("created"), "n": len(t["messages"]),
           "author": first["author"], "brief": brief(first["text"]),
           "anchor": {k: v for k, v in t["anchor"].items() if k in MARK_ANCHOR}}
    for key in ("at", "mark", "claude_chat", "grounding", "loop"):
        if t.get(key):
            out[key] = t[key]
    if t.get("request"):
        out["request"] = {"state": t["request"]["state"]}
    return out


def comment_row(t, ctx, selected):
    first, draft = (t["messages"] or [{"author": "", "text": ""}])[0], t["status"] == "draft"
    n = len(t["messages"])
    cls = "row thread-row" + (" resolved" if t["status"] == "resolved" else "") + (" draft" if draft else "") + \
        (" selected" if selected == t["id"] else "")
    note = "{} · {}".format(first["author"], when(t.get("updated") or t.get("created"))) + \
        (" · {} repl{}".format(n - 1, "ies" if n > 2 else "y") if n > 1 else "")
    out = ['<div{}><span class="row-main"><span class="row-note">{}{}{}</span>'.format(
        attrs(class_=cls, data_id=t["id"]), draft_icon() if draft else "", badge() if t.get("claude_chat") else "",
        esc(anchor_label(t["anchor"], ctx))),
        '<span class="row-title clamp">{}</span><span class="row-note">{}</span></span>'.format(esc(brief(first["text"])), esc(note))]
    out.append(comment_chip([t], ctx))
    if t["status"] == "resolved":
        out.append('<span class="chip ok">resolved</span>')
    if (t.get("at") or {}).get("status") == "unplaced":
        out.append('<span class="chip" title="{}">unplaced</span>'.format(esc(t["at"].get("reason"))))
    if draft:
        out.append('<span class="chip draft" title="Not posted yet: only you see it. Click to finish it">Draft</span>')
    out.append('<span class="row-actions">')
    if not draft:
        is_open = t["status"] == "open"
        label = "Resolve" if is_open else "Reopen"
        out.append('<button type="button"{}{}>{}</button>'.format(
            attrs(class_="row-act " + ("row-resolve" if is_open else "row-reopen"), title=label, aria_label=label),
            post(ctx, "thread", t["id"], "status", vals={"status": "resolved" if is_open else "open"}),
            RESOLVE if is_open else REOPEN))
    if draft or mine(t, ctx.user):
        label = "Delete draft" if draft else "Delete comment"
        out.append('<button type="button"{}>{}</button>'.format(
            attrs(class_="row-act row-delete", title=label, aria_label=label, data_del="draft" if draft else "comment"), TRASH))
    out.append("</span></div>")
    return "".join(out)


def comments_list(threads, ctx, q="", open_only=True, selected=None, oob=False):
    """comments_poll without the snapshot. -> (html, etag)"""
    return comments_poll(threads, ctx, q, open_only, selected, oob)[:2]


def comments_poll(threads, ctx, q="", open_only=True, selected=None, oob=False, prev=None):
    """The comments list: the threads listed (open ones and one's drafts, or all), newest
    first, matching the filter `q`; each row opens its thread (main.js), Resolve or Reopen
    and Delete on the row. Polled by htmx (every poll ms while a request is queued or
    worked on, else every 5 polls) with its ETag; the marks and pins come from ui/marks.
    -> (html, etag, snapshot, delta count or None). With `prev`, the snapshot of the list the client shows (its
    ETag's), a poll answers only the rows that changed, were added or removed, out of
    band by row id (the 4th item then {count}), when the rows stay in order."""
    needle = (q or "").strip().lower()

    def matches(t):
        text = anchor_label(t["anchor"], ctx) + " " + " ".join(m["author"] + " " + m["text"] for m in t["messages"])
        return not needle or needle in text.lower()

    rows = sorted((t for t in threads if listed(t, open_only) and matches(t)),
                  key=lambda t: t.get("updated") or t.get("created") or "", reverse=True)
    pending = any(t.get("request") for t in threads)
    every = ctx.poll if pending else 5 * ctx.poll
    html_rows = [(t["id"], comment_row(t, ctx, selected)) for t in rows]
    body = "".join(h for _, h in html_rows) or '<p class="muted pad">{}</p>'.format(
        "No open comments." if open_only else "No comments yet.")
    count = sum(1 for t in threads if t["status"] == "open") or ""
    text = '<div{}>{}</div>'.format(
        attrs(id="comments-list", data_project=ctx.project, data_etag=ETAG_TOKEN, data_count=count, hx_get=ctx.url("comments"),
              hx_trigger="every {}ms, desk-refresh".format(every), hx_swap="outerHTML", data_poll="1"),
        body)
    text, etag = stamped(text)   # the same ETag in and out of band: the next poll after an action is a 304
    snap = {"rows": [(i, hashlib.sha1(h.encode("utf-8")).hexdigest()[:12]) for i, h in html_rows], "every": every,
            "count": count, "html": dict(html_rows)}
    if prev is not None:
        delta = comments_delta(prev, snap)
        if delta is not None:
            return delta, etag, snap, {"count": count}
    return (text.replace("<div", '<div hx-swap-oob="true"', 1) if oob else text), etag, snap, None


def comments_delta(prev, snap):
    """The out-of-band rows turning the list of snapshot `prev` into `snap`, or None when
    the whole list is to be sent: the rows kept change order, one side is empty, or the
    poll interval changed (the list's own attributes)."""
    old, new = prev["rows"], snap["rows"]
    if not old or not new or prev["every"] != snap["every"]:
        return None
    oldh, newids = dict(old), {i for i, _ in new}
    kept_old = [i for i, _ in old if i in newids]
    kept_new = [i for i, _ in new if i in oldh]
    if kept_old != kept_new:
        return None

    def sel(i):
        return "#comments-list .thread-row[data-id='{}']".format(esc(i))
    out = []
    for i, _ in old:
        if i not in newids:
            out.append('<div hx-swap-oob="delete:{}"></div>'.format(sel(i)))
    for n, (i, h) in enumerate(new):
        if i in oldh:
            if oldh[i] != h:
                out.append(snap["html"][i].replace("<div", '<div hx-swap-oob="outerHTML:{}"'.format(sel(i)), 1))
            continue
        after = next((j for j, _ in new[n + 1:] if j in oldh), None)
        where = "beforebegin:" + sel(after) if after else "beforeend:#comments-list"
        out.append(snap["html"][i].replace("<div", '<div hx-swap-oob="{}"'.format(where), 1))
    return "".join(out)


def stamped(text):
    """`text` with its ETAG_TOKEN places filled by a hash of the rest. -> (text, etag)"""
    tag = hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]
    return text.replace(ETAG_TOKEN, tag), '"{}"'.format(tag)


# ---- a thread's detail ---------------------------------------------------------------
def message(t, m, ctx):
    head = ['<b>{}</b> <span class="muted">{}</span>'.format(
        esc("Claude · " + model_name(m["model"]) if m["author"] == CLAUDE and m.get("model") else m["author"]), esc(when(m["time"])))]
    if m.get("verdict"):
        head.append('<span class="chip verdict {}">{}</span>'.format(esc(m["verdict"]), esc(VERDICT_LABEL.get(m["verdict"], m["verdict"]))))
    if ctx.user and m["author"] == ctx.user and m["author"] != CLAUDE:
        answered = bool(store.answers_to(t, m["id"]))
        head.append(confirm("msg-del", "del-" + m["id"], '<summary class="msg-delete" aria-label="Delete message" title="Delete message">{}</summary>'.format(TRASH),
                            "Delete this message and Claude's answer?" if answered else "Delete this message?",
                            post(ctx, "thread", t["id"], "delete", vals={"message": m["id"]})))
    return '<div{}><div class="msg-head">{}</div><div class="msg-text">{}</div></div>'.format(
        attrs(class_="msg" + (" claude" if m["author"] == CLAUDE else ""), data_msg=m["id"]), "".join(head), esc(m["text"]))


def request_chip(t, ctx, steps=None):
    """A pending @claude request: queued until Claude claims it, then working, with the
    session's latest step under the line (its age ticking: main.js) and, behind Details,
    its last steps newest first; Stop asks first, in the chip."""
    r, tid = t["request"], t["id"]
    working = r["state"] == "working"
    line = [SPINNER if working else "<span>queued — waiting for Claude</span>"]
    if working and r.get("note"):
        line.append('<span class="request-note">{}</span>'.format(esc(r["note"])))
    if r.get("time"):
        line.append('<span class="request-since muted small"> since {}</span>'.format(esc(when(r["time"]))))
    if working:
        line.append('<button type="button" class="request-details quiet" aria-expanded="false"{}>Details</button>'.format(
            attrs(data_activity=tid, title="What this Claude session did lately")))
    line.append(confirm("stop-confirm", "stop-" + tid, '<summary class="request-stop"{}>Stop</summary>'.format(
        attrs(title="Stop this Claude session" if working else "Cancel this request before Claude starts")),
        "Stop Claude? Changes it already made stay." if working else "Cancel this request?",
        post(ctx, "thread", tid, "stop"), yes="Stop"))
    out = ['<div{}><div class="request-line">{}</div>'.format(
        attrs(class_="request-chip " + r["state"], role="status", data_chip=tid), "".join(line))]
    if working and r.get("step"):
        out.append('<div class="request-step"><span class="request-step-text">{}</span>{}</div>'.format(
            esc(r["step"]), '<span class="request-step-ago muted small"{}>{}</span>'.format(
                attrs(data_since=r["step_time"]), esc(ago(r["step_time"]))) if r.get("step_time") else ""))
    if working:
        items = [s for s in (steps or []) if isinstance(s, dict) and isinstance(s.get("text"), str) and s["text"]]
        if items:
            lis = "".join('<li>{}<span>{}</span></li>'.format(
                '<time class="muted small"{}>{}</time>'.format(attrs(datetime=s["time"]), clock(s["time"]))
                if isinstance(s.get("time"), str) and clock(s["time"]) else "", esc(s["text"])) for s in reversed(items))
            out.append('<ol class="request-activity" aria-label="Recent steps of this Claude session">{}</ol>'.format(lis))
        else:
            out.append('<div class="request-activity muted small">No steps yet.</div>')
    out.append("</div>")
    return "".join(out)


def thread_view(t, ctx, steps=None, ident="thread-view"):
    """The part of a thread's detail that changes while Claude works: its messages and
    request chip; polled (with its ETag) only while a request is pending. `ident`: its id
    (a thread under a plan node or an item has its own). -> (html, etag)"""
    pending = bool(t.get("request"))
    text = '<div{}>{}{}</div>'.format(
        attrs(id=ident, class_="thread-view", data_etag=ETAG_TOKEN,
              hx_get=ctx.url("thread", t["id"], "view") + ("" if ident == "thread-view" else "?ident=" + ident),
              hx_trigger="every {}ms, desk-refresh".format(ctx.poll) if pending else "desk-refresh", hx_swap="outerHTML",
              data_poll="1" if pending else None),
        "".join(message(t, m, ctx) for m in t["messages"]), request_chip(t, ctx, steps) if pending else "")
    return stamped(text)


def thread_detail(t, ctx, steps=None):
    """A thread in the detail panel: where it is, its messages (thread_view) and its reply
    form, outside the polled part so what is typed there stays. A draft: draft_view."""
    if t is None:
        return '<p class="muted">This comment is gone.</p>'
    if t["status"] == "draft":
        return draft_view(t, ctx)
    resolved = t["status"] == "resolved"
    a = t["anchor"]
    head = ["<h2>{}{}</h2>".format(badge() if t.get("claude_chat") else "", '<a href="#"{}>{}</a>'.format(
        attrs(class_="go-anchor", data_go=t["id"], title="Go there"), esc(anchor_label(a, ctx)))), quote_block(a.get("quote"))]
    at = t.get("at") or {}
    if at.get("status") == "unplaced":
        head.append('<p class="meta muted">Unplaced: {}.</p>'.format(esc(at.get("reason"))))
    if at.get("status") == "moved":
        head.append('<p class="meta muted">The text moved; now at line {}.</p>'.format(esc(at.get("line"))))
    if a.get("type") == "pdf" and a.get("bundle") and a["bundle"] != ctx.bundle_id:
        head.append('<p class="meta muted">Placed on an earlier PDF; the spot may have shifted.</p>')
    return '<div{}>{}{}{}</div>'.format(attrs(class_="thread thread-detail" + (" resolved" if resolved else ""),
                                              data_thread=t["id"], data_status=t["status"]),
                                        "".join(head), thread_view(t, ctx, steps)[0], reply_form(t, ctx))


def reply_form(t, ctx):
    """A thread's reply box, Reply and Resolve (Reopen once resolved: no reply box then)."""
    resolved = t["status"] == "resolved"
    # its id: htmx gives the focus back to the new box after a reply (Ctrl+Enter leaves the caret there)
    reply = "" if resolved else '<textarea{}></textarea>'.format(attrs(
        id="reply-" + t["id"], name="text", rows="2", required=True, aria_label="Reply", data_reply_for=t["id"],
        data_keep="reply:" + t["id"],
        placeholder="Reply to Claude" if t.get("claude_chat") else "Reply (@claude, @opus or @fable asks Claude)"))
    buttons = ("" if resolved else '<button type="submit">Reply</button>') + '<button type="button" class="quiet"{}>{}</button>'.format(
        post(ctx, "thread", t["id"], "status", vals={"status": "open" if resolved else "resolved"}), "Reopen" if resolved else "Resolve")
    if resolved and t.get("status_by"):
        buttons += '<span class="muted small">resolved by {}</span>'.format(esc(t["status_by"]))
    return '<form{}>{}<div class="buttons">{}</div></form>'.format(attrs(
        class_="composer reply", hx_post=ctx.url("thread", t["id"], "reply"), hx_swap="none",
        hx_disabled_elt="find button", hx_sync="this:drop"), reply, buttons)


def composer(ctx, anchor, label, ask=False, draft=None, cls="composer new-comment", angle=None):
    """The box of a new comment on source text, a plan node or an item to decide, or of
    one's draft: posted with htmx (ui/comments); what is typed is kept as a draft
    (ui/drafts) 800 ms after the last key and when the box loses the focus; its draft id
    and Delete draft come back in #composer-draft (draft_box). `angle`: a plan node's
    unit, whose "Add as angle" posts the text as an angle of it instead (ui/angle/UNIT/propose)."""
    model = model_name(ctx.default_model)
    placeholder = ("Ask Claude about this… ({}; @claude, @opus or @fable picks another)".format(model) if ask
                   else "Write a comment. Mention @claude, @opus or @fable to ask Claude.")
    head = '<div class="ask-head">{}Ask Claude<span class="muted ask-model"> · {}</span></div>'.format(badge(), esc(model)) if ask else ""
    text = draft["messages"][0]["text"] if draft else ""
    area = '<textarea{}>{}</textarea>'.format(attrs(
        name="text", rows="3", required=True, aria_label=label, placeholder=placeholder, data_draft=draft["id"] if draft else None,
        data_keep="compose:" + json_attr(anchor) if anchor.get("type") != "source" else None,
        hx_post=ctx.url("drafts"), hx_trigger="input changed delay:800ms, blur", hx_swap="none",
        hx_sync="closest form:queue last", hx_disabled_elt="unset"), esc(text))   # (never disabled while typing)
    add = '<button type="button" class="add-as-angle"{}>Add as angle</button>'.format(attrs(
        title="Add this text as an angle of the node (not a comment)", hx_post=ctx.url("angle", angle, "propose"),
        hx_vals=json_attr({"node": anchor.get("node")}), hx_swap="none", hx_disabled_elt="this",
        hx_sync="closest form:queue last")) if angle else ""
    return ('<form{}>{}<input type="hidden" name="anchor"{}>{}{}<div class="buttons"><button type="submit">{}</button>'
            '{}{}</div></form>').format(
        attrs(class_=cls + (" ask-claude" if ask else ""), hx_post=ctx.url("comments"), hx_swap="none",
              hx_disabled_elt="find button", hx_sync="this:queue last"),
        head, attrs(value=json_attr(anchor)), '<input type="hidden" name="ask" value="1">' if ask else "", area, esc(label),
        add, draft_box(ctx, draft["id"] if draft else None))


def draft_box(ctx, draft_id, oob=False):
    """The draft id a composer posts with, and its Delete draft button once there is a draft."""
    return '<span{}><input type="hidden" name="draft"{}>{}</span>'.format(
        attrs(id="composer-draft", hx_swap_oob="true" if oob else None), attrs(value=draft_id or ""),
        '<button type="button" class="quiet discard-draft" title="Delete this draft"{}>Delete draft</button>'.format(
            post(ctx, "thread", draft_id, "discard")) if draft_id else "")


def draft_view(t, ctx):
    a = t["anchor"]
    label = "Ask Claude" if t.get("claude_chat") else COMPOSER_LABEL.get(a.get("type"), "Comment")
    return '<h2>{}{}<a href="#"{}>{}</a> <span class="chip draft">Draft</span></h2>{}{}'.format(
        draft_icon(), badge() if t.get("claude_chat") else "", attrs(class_="go-anchor", data_go=t["id"], title="Go there"),
        esc(anchor_label(a, ctx)), quote_block(a.get("quote")), composer(ctx, a, label, ask=bool(t.get("claude_chat")), draft=t))


def new_comment(ctx, anchor, ask=False):
    """The detail panel for a new comment on source text (a selection in the editor or the PDF)."""
    return "<h2>{}</h2>{}{}".format(esc(anchor_label(anchor, ctx)), quote_block(anchor.get("quote")),
                                    composer(ctx, anchor, "Ask Claude" if ask else COMPOSER_LABEL["source"], ask=ask))


def detail_oob(inner):
    """The detail panel's content, swapped in out of band."""
    return '<div id="detail" class="detail" hx-swap-oob="innerHTML">{}</div>'.format(inner)


def placeholder():
    return '<p class="muted">{}</p>'.format(PLACEHOLDER)
