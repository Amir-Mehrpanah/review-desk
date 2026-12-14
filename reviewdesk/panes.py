"""The plan tree, a plan node's detail (its Goal tab and angles), the items to decide
and an item's detail, and the plan sync icon, as HTML rendered here and swapped into
the page by htmx, as the comments pane is (render.py, whose helpers these use). Every
button and form posts to the server (server.py ui_*), which answers with the fragments
to put in place. The page's own code keeps only the editor and PDF marks, the status
menu (statusmarks.js) and small glue. Standard library only."""
import urllib.parse

from . import render, store
from .render import attrs, esc, post, stamped, ETAG_TOKEN

STATUS_MARK = {"done": "✓", "live": "●", "trial": "◐", "stale": "✗", "draft": "○", "backlog": "◇", "redo": "↻"}
# the writing-loop statuses (goaldata.STATUSES), each with its mark and colour
GOAL_STATUS = {
    "goal-set": ("○", "st-draft"), "angles-proposed": ("?", "st-trial"), "variants-requested": ("?", "st-trial"),
    "angle-chosen": ("◐", "st-live"), "plan-checked": ("◐", "st-live"), "decomposed": ("◐", "st-live"),
    "scaffolded": ("◐", "st-live"), "written": ("●", "st-live"), "done": ("✓", "st-done"),
    "cap": ("!", "st-trial"), "replan": ("↻", "st-trial"), "scaffold-failed": ("✗", "st-stale"),
    "critic-failed": ("✗", "st-stale"), "check-failed": ("✗", "st-stale"),
}
HITL_SHOWN = 10   # the first unsettled items only; the next ones move up as items are settled
VERDICT_BADGE = {"approve": ("Approved", "ok"), "revise": ("Revise requested", "warn")}
LOST_WHY = {"no file": "the file is not among the sources", "not found": "its anchor text is not in the file",
            "ambiguous": "its anchor text occurs more than once"}

_icon = ('<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false"><path fill="none" '
         'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="{}"/></svg>')
WARNING = _icon.format("M12 3 2 21h20zM12 10v5M12 18v.01")
SYNCING = _icon.format("M21 12a9 9 0 0 1-15.5 6.2M3 12a9 9 0 0 1 15.5-6.2M18.5 2v4h-4M5.5 22v-4h4")
TICK = _icon.format("M4 12.5 9.5 18 20 6")


def goal_of(n):
    """A plan node's goal data (its <id>.goal.json, read at publish), or None."""
    g = (n or {}).get("goal")
    return g if g and not g.get("error") else None


def goal_text(g):
    return ((g.get("takeaway") or {}).get("text")) or g.get("goal") or ""


def open_on(threads, **anchor):
    """The threads (not drafts) whose anchor has all the fields of `anchor`."""
    return [t for t in threads if t["status"] != "draft" and all(t["anchor"].get(k) == v for k, v in anchor.items())]


def comment_chip(threads):
    n = sum(1 for t in threads if t["status"] == "open")
    return '<span class="chip note" title="Open comments">{}</span>'.format(n) if n else ""


def my_draft(threads, user, **anchor):
    """One's draft on a plan node or an item (its composer shows it), not of a Claude chat."""
    return next((t for t in threads if t["status"] == "draft" and t.get("author") == user and not t.get("claude_chat")
                 and all(t["anchor"].get(k) == v for k, v in anchor.items())), None)


def detail_stamp(src, text):
    """A detail panel's content and, last in it, its source and ETag (main.js refreshes
    the panel with them: a 304 when nothing changed). -> (html, etag)"""
    return stamped(text + '<span id="detail-stamp" hidden{}></span>'.format(attrs(data_src=src, data_etag=ETAG_TOKEN)))


def oob(text):
    """A fragment whose root has an id, swapped in out of band."""
    return text.replace("<div", '<div hx-swap-oob="true"', 1)


# ---- the plan tree ---------------------------------------------------------------------
class Plan:
    """The live plan (App.plan) with the plan check of the files on disk now (plan_check;
    None without a plan directory: the bundle's places), the angles and the threads."""

    def __init__(self, data, check, angles, threads):
        self.nodes = data.get("nodes") or {}
        self.roots = data.get("roots") or []
        self.check = check
        self.angles = angles or {}
        self.threads = threads

    def place(self, n):
        """A node's place: the check's (lines of the files on disk now, live) when there is
        a check, else the bundle's."""
        if not n:
            return None
        if self.check is not None:
            live = self.check["nodes"].get(n["id"])
            return dict(live, live=True) if live else None
        return n.get("source")

    def kids(self, n):
        """A node's children as shown: paragraph nodes in their markers' order in the file on
        disk now, the bundle's children not in it after them."""
        children = n.get("children") or []
        order = ((self.check or {}).get("order") or {}).get(n["id"])
        if not order:
            return children
        kids = [k for k in order if k in self.nodes and k in children]
        return kids + [k for k in children if k not in kids]

    def default_collapsed(self):
        """The first two levels open; deeper nodes with children start closed."""
        out = set()

        def walk(i, depth, seen):
            n = self.nodes.get(i)
            if not n or i in seen:
                return
            seen.add(i)
            if depth >= 2 and n.get("children"):
                out.add(i)
            for kid in n.get("children") or []:
                walk(kid, depth + 1, seen)
        seen = set()
        for root in self.roots:
            walk(root, 0, seen)
        return out

    def text(self, n):
        g = goal_of(n)
        parts = [n.get("title"), n["id"], n.get("note"), n.get("status")]
        if g:
            parts += [goal_text(g["goal"]), g["goal"].get("status")]
        return " ".join(p or "" for p in parts)


def status_button(kind, node_id, status, inner, cls=""):
    """A status icon that opens the status menu (main.js, statusmarks.js statusMenu), whose
    pick is posted (ui/status)."""
    return '<button type="button"{}>{}</button>'.format(attrs(
        class_="status-edit " + cls, aria_haspopup="menu", title="Change the status",
        aria_label="Change the status ({})".format(status or "none"), data_status_edit=node_id,
        data_status_kind=kind, data_status=status or ""), inner)


def place_chip(p, n):
    src = p.place(n)
    if src and src.get("live") and src.get("unwritten"):
        return '<span class="chip"{}>not written yet</span>'.format(
            attrs(title="Its marker at {}:{} is bare".format(src.get("file"), src.get("marker_line"))))
    if not src or not src.get("live") or not (src.get("removed") or src.get("conflict")):
        return ""
    return '<span class="chip warn"{}>{}</span>'.format(attrs(title=src.get("reason")),
                                                        "marker removed" if src.get("removed") else "two nodes, one paragraph")


def goal_chip(n):
    if (n.get("goal") or {}).get("error"):
        return '<span class="chip warn"{}>goal data unreadable</span>'.format(attrs(title=n["goal"]["error"]))
    g = goal_of(n)
    return '<span class="chip goal-chip" title="Writing-loop status (its goal data)">{}</span>'.format(
        esc(g["goal"].get("status") or "goal")) if g else ""


def angles_chip(record):
    if not record or not record.get("proposals"):
        return ""
    k = len(record["proposals"])
    chosen = bool(record.get("choice"))
    return '<span{}>{}{} angle{}</span>'.format(
        attrs(class_="chip" + (" ok" if chosen else ""), title="An angle is chosen" if chosen else "Angles proposed, none chosen"),
        "✓ " if chosen else "", k, "s" if k > 1 else "")


def unplanned_row(u, depth, ctx, shas):
    add = ""
    if u.get("parent"):
        add = '<button type="button" class="add-node"{}{}>Add node</button>'.format(
            attrs(title="Add a plan node under {} and its marker above the paragraph".format(u["parent"]), data_file=u["file"]),
            post(ctx, "plannode", vals={"action": "add", "file": u["file"], "line": u["line"], "sha": shas.get(u["file"]) or ""}))
    return ('<div{}><span class="twist none"></span><span class="status st-none" title="Unplanned paragraph">¶</span>'
            '<span class="row-main"><span class="row-title">{} …</span><span class="row-note">{}</span></span>{}</div>').format(
        attrs(class_="row para-row", style="padding-left:{}px".format(6 + depth * 14),
              title="{}:{}-{}".format(u["file"], u["line"], u["end_line"]), data_file=u["file"], data_line=u["line"],
              data_end=u["end_line"]),
        esc(u.get("words")), esc("Unplanned paragraph · {}:{}".format(u["file"], u["line"]) + ("" if u.get("parent") else " · " + (u.get("reason") or ""))),
        add)


def stray_row(c, ctx):
    create = ""
    if c.get("parent"):
        create = '<button type="button" class="create-node"{}{}>Create node {}</button>'.format(
            attrs(title="Create the plan node {} under {} (backlog)".format(c["nodes"][0], c["parent"]), data_file=c["file"]),
            post(ctx, "plannode", vals={"action": "create", "file": c["file"], "line": c["line"], "node": c["nodes"][0]}),
            esc(c["nodes"][0]))
    note = "{} · {}:{}".format(c.get("reason"), c["file"], c["line"]) + (" · " + c["why"] if c.get("why") else "")
    return ('<div{}><span class="twist none"></span><span class="status st-stale">!</span><span class="row-main">'
            '<span class="row-title">{}</span><span class="row-note">{}</span></span>{}</div>').format(
        attrs(class_="row para-row conflict-row", title="{}:{}".format(c["file"], c["line"]), data_file=c["file"],
              data_line=c["line"], data_end=c["line"], data_marker=c["nodes"][0]),
        esc(", ".join(c["nodes"])), esc(note), create)


def plan_list(p, ctx, q="", toggled=(), pick=None, oob_swap=False):
    """The plan tree: the nodes that match the filter `q` and their ancestors, indented by
    depth and foldable (`toggled`: the nodes whose fold differs from the default, kept by
    the page in a cookie), each with its status icon (the status menu), place, goal,
    angles and open comments; the paragraph changes on disk (planmarks.py) with Add node
    and Create node. Polled with its ETag. -> (html, etag)"""
    needle = (q or "").strip().lower()
    check = p.check or {}
    shas = check.get("shas") or {}
    unplanned = check.get("unplanned") or []
    match = (lambda u: not needle or needle in (u.get("words", "") + " " + u["file"]).lower())
    out = []
    loose = [u for u in unplanned if not (u.get("parent") and u["parent"] in p.nodes) and match(u)]
    strays = [c for c in check.get("conflicts") or [] if all(i not in p.nodes for i in c["nodes"])]
    if loose or strays:
        out.append('<div class="section-head">Paragraph changes outside the plan tree</div>')
        out += [unplanned_row(u, 0, ctx, shas) for u in loose]
        out += [stray_row(c, ctx) for c in strays]
    keep = set()
    if needle:
        for n in p.nodes.values():
            if needle in p.text(n).lower():
                cur, seen = n, set()
                while cur and cur["id"] not in seen:
                    seen.add(cur["id"])
                    keep.add(cur["id"])
                    cur = p.nodes.get(cur.get("parent"))
    collapsed = p.default_collapsed() ^ set(toggled)
    on_node = {}
    for t in p.threads:
        if t["anchor"].get("type") == "plan":
            on_node.setdefault(t["anchor"].get("node"), []).append(t)
    rows, seen = [], set()

    def walk(i, depth):
        n = p.nodes.get(i)
        if not n or (needle and i not in keep) or i in seen:
            return
        seen.add(i)
        kids = p.kids(n)
        closed = not needle and i in collapsed
        status = n.get("status")
        twist = '<span{}>{}</span>'.format(attrs(class_="twist" + ("" if kids else " none"), data_fold=i if kids else None),
                                          ("▸" if closed else "▾") if kids else "")
        icon = status_button("plan", i, status, '<span{}>{}</span>'.format(
            attrs(class_="status st-" + (status or "none"), title=status), STATUS_MARK.get(status, "?")))
        note = "{} · {}".format(status, n["note"]) if n.get("note") else (status or "")
        rows.append('<div{}>{}{}<span class="row-main"><span class="row-title">{}</span><span class="row-note">{}</span></span>'
                    '{}{}{}{}</div>'.format(
                        attrs(class_="row plan-row" + (" selected" if pick == ("plan", i) else ""),
                              style="padding-left:{}px".format(6 + depth * 14), data_id=i, title=i),
                        twist, icon, esc(n.get("title")), esc(note), place_chip(p, n), goal_chip(n),
                        angles_chip(p.angles.get("plan:" + i)), comment_chip(open_on(on_node.get(i, []), type="plan"))))
        if closed:
            return
        for kid in kids:
            walk(kid, depth + 1)
        rows.extend(unplanned_row(u, depth + 1, ctx, shas) for u in unplanned if u.get("parent") == i and match(u))

    if not needle or keep:
        for root in p.roots:
            walk(root, 0)
    out += rows
    if not out:
        out.append('<p class="muted pad">{}</p>'.format("No plan node matches." if needle else "This project has no plan tree."))
    text = '<div{}>{}</div>'.format(attrs(
        id="plan-list", data_project=ctx.project, data_etag=ETAG_TOKEN, data_count=len(p.nodes) or "",
        hx_get=ctx.url("plan"), hx_trigger="every {}ms, desk-refresh".format(5 * ctx.poll), hx_swap="outerHTML",
        data_poll="1"), "".join(out))
    text, etag = stamped(text)
    return (oob(text) if oob_swap else text), etag


# ---- a plan node's detail --------------------------------------------------------------
def place_notice(p, src):
    """A node that names no place and is no heading shows its parent's place (inherited);
    a node with no place says why (plantree.py)."""
    if src.get("how") == "inherited":
        parent = p.nodes.get(src.get("from"))
        text = "Inherited from {}: {}.".format(parent.get("title") if parent else src.get("from"), src.get("reason"))
    else:
        text = "No place: {}.".format(src.get("reason"))
    return '<p class="notice place-notice" role="note">{}</p>'.format(esc(text))


def status_mark(g):
    mark, cls = GOAL_STATUS.get(g.get("status"), ("?", "st-none"))
    return '<span{}>{}</span>'.format(attrs(class_="status " + cls, title=g.get("status")), mark)


def goal_view(n, gd):
    """A node's goal data (goaldata.py): its writing-loop status (the status menu), the
    unit's facts, takeaway and links, the angle chosen in it, its sentence goals, and the
    document context."""
    g = gd["goal"]
    facts = []
    for x in (g.get("unit"), g.get("role"), g.get("shape"), g.get("function")):
        if x and x not in facts:
            facts.append(x)
    out = ["<h3>Goal</h3>", '<p class="meta goal-meta">{}{}</p>'.format(
        status_button("goal", n["id"], g.get("status"), status_mark(g) + " " + esc(g.get("status") or "no status"), "status-chip"),
        "".join(" · " + esc(x) for x in facts)),
        '<p class="takeaway">{}</p>'.format(esc(goal_text(g) or "(none yet)"))]
    take = g.get("takeaway") or {}
    if take.get("motivation"):
        out.append('<p class="meta muted">Motivation: {}</p>'.format(esc(take["motivation"])))
    if g.get("goal") and take.get("text") and g["goal"] != take["text"]:
        out.append('<p class="meta">Goal: {}</p>'.format(esc(g["goal"])))
    links = [(k, v) for k, v in (("Builds on", g.get("builds_on")), ("Prepares", g.get("prepares")),
                                 ("Narrative", g.get("narrative"))) if v]
    if links:
        out.append('<ul class="meta">{}</ul>'.format("".join("<li>{}: {}</li>".format(esc(k), esc(v)) for k, v in links)))
    angle = g.get("angle") or {}
    if angle.get("chosen"):
        a = next((x for r in gd.get("rounds") or [] for x in r.get("angles") or [] if x.get("id") == angle["chosen"]), None)
        out.append('<p class="meta ok-text">In the goal data: angle {}{}{}{}</p>'.format(
            esc(angle["chosen"]), " ({})".format(esc(a.get("label"))) if a else "",
            ": " + esc(angle["text"]) if angle.get("text") else "",
            ", chosen by " + esc(angle["chosen_by"]) if angle.get("chosen_by") else ""))
    sentences = gd.get("sentences") or []
    if sentences:
        out.append('<h3>Sentences</h3><ol class="sentences">{}</ol>'.format("".join(
            '<li{}>{} {}{}</li>'.format(attrs(data_id=x.get("id") or ""), status_mark(x), esc(goal_text(x) or "(no goal yet)"),
                                        '<span class="muted small"> · {}</span>'.format(esc(x["role"])) if x.get("role") else "")
            for x in sentences)))
    context = {k: v for k, v in (gd.get("context") or {}).items() if isinstance(v, str)}
    if gd.get("context"):
        out.append('<details class="goal-context"><summary>Document context</summary><ul class="meta">{}</ul></details>'.format(
            "".join("<li>{}: {}</li>".format(esc(k), esc(v)) for k, v in context.items())))
    return "".join(out)


def angle_row(unit, x, record, ctx, node_id):
    """One angle: chosen with its radio, its rank, outline and how it serves the takeaway; Edit."""
    pr = x["p"]
    choice = record.get("choice") or {}
    chosen = choice.get("proposal") == pr["id"]
    rank = x["rank"]
    meta = (pr["ref"] + " · " if pr.get("ref") else "") + "proposed by {} · {}".format(pr.get("author"), render.when(pr.get("created"))) + \
        (" · edited by " + pr["edited_by"] if pr.get("edited_by") else "")
    return ('<div{}><label class="angle-pick"><input{}>{}<span class="angle-statement">{}</span></label>{}{}'
            '<div class="meta muted small">{} <button type="button" class="link"{}>Edit</button></div>{}</div>').format(
        attrs(class_="angle" + (" chosen" if chosen else ""), data_angle=pr["id"], data_ref=pr.get("ref") or "", data_rank=rank or ""),
        attrs(type="radio", name="angle-" + unit, checked=chosen, value=pr["id"], hx_post=ctx.url("angle", unit, "choose"),
              hx_vals=render.json_attr({"id": pr["id"], "node": node_id}), hx_trigger="change", hx_swap="none"),
        '<span class="rank"{}>#{}</span>'.format(attrs(title="rank {} in round {}".format(rank, x["round"])), rank) if rank else "",
        esc(pr.get("statement")),
        '<pre class="outline">{}</pre>'.format(esc(pr["outline"])) if pr.get("outline") else "",
        '<div class="meta small serves">Serves the takeaway: {}</div>'.format(esc(x["info"]["serves_takeaway"]))
        if x["info"].get("serves_takeaway") else "",
        esc(meta), attrs(hx_get=ctx.url("angle", unit, pr["id"], "edit") + "?node=" + urllib.parse.quote(node_id), hx_target="closest .angle",
                         hx_swap="outerHTML"),
        '<div class="meta small ok-text">Chosen by {} · {}</div>'.format(esc(choice.get("author")), esc(render.when(choice.get("time"))))
        if chosen else "")


def angle_edit(unit, pr, ctx, node_id):
    """An angle's edit form, in place of its row (Cancel: the panel again)."""
    return ('<div{}><form{}><input type="hidden" name="id"{}><input type="hidden" name="node"{}><input{}><textarea{}>{}</textarea>'
            '<div class="buttons"><button type="submit">Save angle</button><button type="button" class="quiet"{}>Cancel</button>'
            '</div></form></div>').format(
        attrs(class_="angle editing", data_angle=pr["id"], data_ref=pr.get("ref") or ""),
        attrs(class_="composer", hx_post=ctx.url("angle", unit, "edit"), hx_swap="none", hx_disabled_elt="find button"),
        attrs(value=pr["id"]), attrs(value=node_id),
        attrs(type="text", name="statement", value=pr.get("statement") or "", aria_label="Angle statement", autofocus=True,
              data_keep="angle:{}:statement".format(pr["id"])),
        attrs(name="outline", rows="3", aria_label="Outline", data_keep="angle:{}:outline".format(pr["id"])), esc(pr.get("outline") or ""),
        attrs(hx_get=ctx.url("plan", node_id), hx_target="#detail", hx_swap="innerHTML"))


def angles_view(unit, record, gnode, ctx, node_id):
    """The angles of a unit. With goal data each proposal is matched to its angle in the
    goal data's rounds (by ref or desk id) for its round, rank and how it serves the
    takeaway; the current round first, ranked, then angles the reviewers added, then the
    earlier rounds."""
    record = record or {"proposals": [], "choice": None}
    rounds = (gnode or {}).get("rounds") or []
    tree = [a for r in rounds for a in r.get("angles") or []]

    def info_of(pr):
        return next((a for a in tree if (pr.get("ref") and a.get("id") == pr["ref"]) or (a.get("desk_id") and a["desk_id"] == pr["id"])), {})
    items = []
    for pr in record.get("proposals") or []:
        info = info_of(pr)
        items.append({"p": pr, "info": info, "round": pr.get("round") or info.get("round"), "rank": pr.get("rank") or info.get("rank")})
    numbered = [x["round"] for x in items if x["round"]]
    current = max(numbered) if numbered else (rounds[-1].get("round") if rounds else None)

    def by_rank(x):
        return x["rank"] or 99
    out = ['<div class="angles"><h3>Angles</h3>']
    if not items:
        last = rounds[-1] if rounds else None
        if last and last.get("angles"):
            out.append('<p class="muted small">Round {} is only in the goal data: it was not posted to the desk, so it cannot be '
                       'chosen here.</p>'.format(esc(last.get("round"))))
            for a in last["angles"]:
                out.append('<div class="angle tree-only"><div><span class="rank">#{}</span> <span class="angle-statement">{}: {}</span></div>{}</div>'.format(
                    esc(a.get("rank") or "?"), esc(a.get("label")), esc(a.get("summary")),
                    '<div class="meta small serves">Serves the takeaway: {}</div>'.format(esc(a["serves_takeaway"])) if a.get("serves_takeaway") else ""))
        else:
            out.append('<p class="muted small">No angle proposed yet. An angle is one line on how this unit will present its point.</p>')
    if current:
        r = next((x for x in rounds if x.get("round") == current), None)
        kind = ""
        if r and r.get("kind"):
            kind = " · " + ("variants" + (" of " + r["base"] if r.get("base") else "") if r["kind"] == "variants" else "explore")
        out.append('<p class="meta round-head">Round {}{}{}</p>'.format(
            esc(current), esc(kind), '<span class="muted"> · asked: “{}”</span>'.format(esc(r["feedback"])) if r and r.get("feedback") else ""))
    out += [angle_row(unit, x, record, ctx, node_id) for x in sorted((y for y in items if current and y["round"] == current), key=by_rank)]
    out += [angle_row(unit, x, record, ctx, node_id) for x in items if not x["round"]]
    earlier = [y for y in items if y["round"] and y["round"] != current]
    if earlier:
        choice = record.get("choice") or {}
        is_open = any(choice.get("proposal") == x["p"]["id"] for x in earlier)
        out.append('<details class="earlier"{}><summary>Earlier rounds ({} angle{})</summary>'.format(
            " open" if is_open else "", len(earlier), "s" if len(earlier) > 1 else ""))
        for rnd in sorted({x["round"] for x in earlier}, reverse=True):
            out.append('<p class="meta muted">Round {}</p>'.format(esc(rnd)))
            out += [angle_row(unit, x, record, ctx, node_id) for x in sorted((y for y in earlier if y["round"] == rnd), key=by_rank)]
        out.append("</details>")
    if record.get("choice"):
        out.append('<button type="button" class="link small"{}>Clear the choice</button>'.format(
            post(ctx, "angle", unit, "choose", vals={"id": "", "node": node_id})))
    out.append('<p class="muted small">To add an angle of your own, write it in the node\'s comment box and press Add as angle.</p>')
    if gnode:
        out.append('<p class="muted small">To ask for variants or a new set, comment on this node (“like r1a but …”); the workflow '
                   'reads choices and comments when it resumes.</p>')
    out.append("</div>")
    return "".join(out)


def goal_tab(n, src, record, ctx):
    """The Goal tab under a node's comments: the goal (one sentence, saved to its goal data:
    ui/goal/ID), the goal data, the angles, and "Ask Claude for angles" and "Write paragraph",
    each a Claude chat on the node (ui/goal/ID/angles or /write). Write paragraph needs a goal
    and the node's marker above a paragraph or bare."""
    g = goal_of(n)
    goal = (g or {}).get("goal") or {}
    out = ['<section{}>'.format(attrs(class_="goal-tab", data_node=n["id"]))]
    if (n.get("goal") or {}).get("error"):
        out.append('<p class="notice" role="note">Goal data: {}.</p>'.format(esc(n["goal"]["error"])))
    out.append(goal_view(n, g) if g else "<h3>Goal</h3>")
    out.append('<form{}><label class="meta">Goal</label><textarea{}>{}</textarea><div class="buttons">'
               '<button type="submit" class="save-goal">{}</button></div></form>'.format(
                   attrs(class_="goal-form", hx_post=ctx.url("goal", n["id"]), hx_swap="none", hx_disabled_elt="find button"),
                   attrs(name="goal", rows="2", aria_label="Goal", required=True, data_keep="goal:" + n["id"],
                         placeholder="The takeaway: one sentence the reader comes away with"),
                   esc(goal.get("goal") or ""), "Save goal" if g and goal.get("goal") else "Set goal"))
    out.append(angles_view("plan:" + n["id"], record, g, ctx, n["id"]))
    placed = bool(src) and src.get("how") == "marker" and not src.get("missing")
    why = "Set the goal first" if not goal.get("goal") else (
        "" if placed else "The node's marker must be above a paragraph, or followed by a blank line for a paragraph not written yet")
    out.append('<div class="buttons goal-actions"><button type="button"{}{}>Ask Claude for angles</button>'
               '<button type="button"{}{}>Write paragraph</button></div>'.format(
                   attrs(class_="ask-angles", disabled=not goal.get("goal"),
                         title="A Claude chat on this node: propose angles for its goal" if goal.get("goal") else "Set the goal first"),
                   post(ctx, "goal", n["id"], "angles"),
                   attrs(class_="write-paragraph", disabled=bool(why),
                         title=why or "A Claude chat on this node: run the write-paragraph loop for it (plan status trial once written)"),
                   post(ctx, "goal", n["id"], "write")))
    out.append("</section>")
    return "".join(out)


def thread_block(t, ctx, steps=None):
    """A thread under a plan node or an item to decide: its messages and request chip (the
    server's thread view, polled while a request is pending) and its reply form."""
    resolved = t["status"] == "resolved"
    head = '<div class="ask-head">{}Chat with Claude</div>'.format(render.badge()) if t.get("claude_chat") else ""
    return '<div{}>{}{}{}</div>'.format(
        attrs(class_="thread" + (" resolved" if resolved else ""), data_thread=t["id"], data_status=t["status"]),
        head, render.thread_view(t, ctx, steps, ident="thread-view-" + t["id"])[0], render.reply_form(t, ctx))


def plan_detail(p, node_id, ctx, record, threads, steps):
    """A plan node in the detail panel: its status (the status menu), place, comments (each
    thread, and the comment box with Add as angle), its Goal tab and its plan text.
    -> (html, etag)"""
    n = p.nodes.get(node_id)
    if not n:
        return detail_stamp("plan/" + node_id, '<p class="muted">This plan node is not in the published plan tree.</p>')
    status = n.get("status")
    out = ["<h2>{}</h2>".format(esc(n.get("title"))),
           '<p class="meta">{}{}</p>'.format(
               status_button("plan", node_id, status, '<span{}>{} {}</span>'.format(
                   attrs(class_="status st-" + (status or "none")), STATUS_MARK.get(status, "?"), esc(status)), "status-chip"),
               " · " + esc(n["note"]) if n.get("note") else "")]
    src = p.place(n)
    where = ""
    if src and not src.get("missing") and src.get("file"):
        end = src.get("end_line") or 0
        where = ' · <a href="#"{}>{}:{}{}</a>'.format(attrs(class_="go-plan", data_node=node_id), esc(src["file"]),
                                                      esc(src.get("line")), "-{}".format(end) if end > (src.get("line") or 0) else "")
    elif src and src.get("file"):
        where = " · " + esc(src["file"])
    out.append('<p class="meta muted">{}{}</p>'.format(esc(node_id), where))
    if src and (src.get("missing") or src.get("how") == "inherited"):
        out.append(place_notice(p, src))
    if src and src.get("live") and src.get("removed"):
        out.append('<p><button type="button" class="remove-node"{}{}>Remove node</button></p>'.format(
            post(ctx, "plannode", vals={"action": "remove", "node": node_id}),
            attrs(hx_confirm="Remove plan node {}? Its marker is gone from the source; its plan file (and its goal data) is "
                             "deleted.".format(node_id))))
    out.append("<h3>Comments</h3>")
    anchor = {"type": "plan", "node": node_id}
    out += [thread_block(t, ctx, steps.get(t["id"])) for t in open_on(threads, **anchor)]
    out.append(render.composer(ctx, anchor, "Comment on this node", draft=my_draft(threads, ctx.user, **anchor),
                               cls="composer node-comment", angle="plan:" + node_id))
    out.append(goal_tab(n, src, record, ctx))
    if n.get("body"):
        out.append('<details class="body"><summary>Plan text</summary><pre>{}</pre></details>'.format(esc(n["body"])))
    return detail_stamp("plan/" + node_id, "".join(out))


# ---- the items to decide ----------------------------------------------------------------
def places(item):
    """The places of an item: `where` (JSON), else its file references and page (text)."""
    if item.get("where"):
        return item["where"]
    page = item["pages"][0] if item.get("pages") else None
    refs = [{"file": r["file"], "lines": r["lines"][0] if r.get("lines") else None, "page": page} for r in item.get("refs") or []]
    return refs or ([{"file": None, "lines": None, "page": page}] if page else [])


def place_label(pl):
    if pl.get("how") == "lost":
        return "{} (anchor lost)".format(pl.get("file"))
    lines = ""
    if pl.get("lines"):
        a, b = pl["lines"][0], pl["lines"][1]
        lines = ":{}".format(a if a == b else "{}-{}".format(a, b))
    return " ".join(x for x in ((pl["file"] + lines) if pl.get("file") else None,
                                "(p {})".format(pl["page"]) if pl.get("page") else None) if x)


def settled(v):
    """Approved, or revise requested and not yet answered by Claude."""
    return bool(v) and not (v["verdict"] == "revise" and v["answered"])


def verdict_badge(v):
    if not v:
        return ""
    if v["verdict"] == "revise" and v["answered"]:
        return '<span class="chip note" title="Claude answered the revise request">Revised</span>'
    text, cls = VERDICT_BADGE[v["verdict"]]
    return '<span{}>{}</span>'.format(attrs(class_="chip verdict " + cls, title="{} by {}, {}".format(
        text, v["author"], render.when(v["time"]))), text)


def hitl_list(hitl, threads, ctx, q="", show_settled=False, pick=None, oob_swap=False):
    """The items to decide: the first HITL_SHOWN unsettled ones matching the filter `q` (and
    the settled ones with "show settled"), by section, each with its verdict and open
    comments. -> (html, etag)"""
    needle = (q or "").strip().lower()
    items = hitl.get("items") or []
    on_item = {}
    for t in threads:
        if t["anchor"].get("type") == "hitl" and t["status"] != "draft":
            on_item.setdefault(t["anchor"].get("item"), []).append(t)
    verdicts = {i["id"]: store.item_verdict(on_item.get(i["id"], [])) for i in items}
    matching = [i for i in items if not needle or needle in (i.get("text", "") + " " + " ".join(i.get("notes") or [])).lower()]
    still = [i for i in matching if not settled(verdicts[i["id"]])]
    shown = {i["id"] for i in still[:HITL_SHOWN]}
    if show_settled:
        shown |= {i["id"] for i in matching if settled(verdicts[i["id"]])}
    out = []
    for section in hitl.get("sections") or []:
        mine = [i for i in items if i.get("section") == section.get("number") and i["id"] in shown]
        if not mine and (needle or not section.get("notes")):
            continue
        out.append('<div class="section-head">{}</div>'.format(esc(
            section["title"] if section.get("plain") else "{}. {}".format(section.get("number"), section.get("title")))))
        if not needle:
            out += ['<div class="section-note">{}</div>'.format(esc(note)) for note in section.get("notes") or []]
        for item in mine:
            first = (places(item) or [None])[0]
            note = " · ".join(x for x in (item.get("kind") if item.get("where") else None, place_label(first) if first else None) if x)
            v = verdicts[item["id"]]
            out.append('<div{}>{}<span class="row-main"><span class="row-title clamp">{}</span><span class="row-note">{}</span>'
                       '</span>{}{}</div>'.format(
                           attrs(class_="row hitl-row" + (" selected" if pick == ("hitl", item["id"]) else "") +
                                 (" settled" if settled(v) else ""), data_id=item["id"]),
                           "" if item.get("plain") else '<span class="num">{}</span>'.format(esc(item["id"])),
                           esc(item.get("text")), esc(note), verdict_badge(v), comment_chip(on_item.get(item["id"], []))))
    if len(still) > HITL_SHOWN:
        out.append('<p class="muted pad">The first {} of {} open items; the rest follow as these are settled.</p>'.format(HITL_SHOWN, len(still)))
    done = len(matching) - len(still)
    if done and not show_settled:
        out.append('<p class="muted pad">{} settled item{} hidden (show settled).</p>'.format(done, "s" if done > 1 else ""))
    if not out:
        out.append('<p class="muted pad">{}</p>'.format("No item matches." if needle else "This project has no human-in-the-loop file."))
    count = sum(1 for i in items if not settled(verdicts[i["id"]]))
    text = '<div{}>{}</div>'.format(attrs(
        id="hitl-list", data_project=ctx.project, data_etag=ETAG_TOKEN, data_count=count or "", hx_get=ctx.url("hitl"),
        hx_trigger="desk-refresh", hx_swap="outerHTML"), "".join(out))
    text, etag = stamped(text)
    return (oob(text) if oob_swap else text), etag


def lost_note(pl):
    why = LOST_WHY.get(pl.get("anchor_status"), pl.get("anchor_status"))
    stated = ", ".join(x for x in ("lines " + "-".join(str(v) for v in pl["stated_lines"]) if pl.get("stated_lines") else None,
                                   "p {}".format(pl["page"]) if pl.get("page") else None) if x)
    return "No place: {}".format(why) + (" (it stated {}; not used)".format(stated) if stated else "") + "."


def verdict_box(item, v, ctx):
    """Approve, Revise (its feedback box, made from a template by main.js; Esc cancels) and,
    once a verdict stands, Withdraw; each posted (ui/verdict)."""
    iid = item["id"]
    if v:
        return ('<div class="verdict-box" role="group" aria-label="Verdict"><p class="meta">{} by {} · {}{}</p>{}'
                '<div class="buttons"><button type="button" class="quiet" aria-label="Withdraw the verdict on this item"{}>'
                'Withdraw</button></div></div>').format(
            verdict_badge(v), esc(v["author"]), esc(render.when(v["time"])),
            " · Claude answered" if v["verdict"] == "revise" and v["answered"] else "",
            '<blockquote class="feedback">{}</blockquote>'.format(esc(v["text"])) if v["verdict"] == "revise" else "",
            post(ctx, "verdict", vals={"item": iid, "verdict": "withdraw"}))
    form = ('<form{}><textarea{}></textarea><div class="buttons"><button type="submit" aria-label="Send the revise feedback">Send'
            '</button><button type="button" class="quiet revise-cancel">Cancel</button></div></form>').format(
        attrs(class_="composer revise-form", hx_post=ctx.url("verdict"), hx_vals=render.json_attr({"item": iid, "verdict": "revise"}),
              hx_swap="none", hx_disabled_elt="find button", hx_sync="this:drop"),
        attrs(name="text", rows="3", required=True, placeholder="What should change? (Esc cancels)", aria_label="Revise feedback",
              data_keep="revise:" + iid))
    return ('<div class="verdict-box" role="group" aria-label="Verdict"><div class="buttons"><button type="button" class="approve" '
            'aria-label="Approve this item"{}>Approve</button><button type="button" class="revise" aria-label="Ask Claude to revise '
            'this item" aria-expanded="false">Revise</button></div><div class="revise-slot"></div><template class="revise-template">'
            '{}</template></div>').format(post(ctx, "verdict", vals={"item": iid, "verdict": "approve"}), form)


def hitl_detail(hitl, item_id, ctx, threads, steps):
    """An item to decide in the detail panel: its text, notes, options, places (each a link
    to it), the verdict buttons, its comments and comment box. -> (html, etag)"""
    item = next((i for i in hitl.get("items") or [] if i["id"] == item_id), None)
    if not item:
        return detail_stamp("hitl/" + item_id, '<p class="muted">This item is not in the published file.</p>')
    out = ["<h2>{}</h2>".format(esc(item.get("section_title") if item.get("plain") else "{} · {}".format(item_id, item.get("section_title"))))]
    if item.get("where"):
        out.append('<p class="meta"><span class="chip kind">{}</span> <span class="muted">{}</span></p>'.format(esc(item.get("kind")), esc(item_id)))
    out.append('<p class="item-text">{}</p>'.format(esc(item.get("text"))))
    if item.get("notes"):
        out.append("<ul>{}</ul>".format("".join("<li>{}</li>".format(esc(x)) for x in item["notes"])))
    if item.get("options"):
        out.append('<p class="meta">Options</p><ul class="options">{}</ul>'.format("".join(
            '<li{}>{}{}</li>'.format(attrs(class_="recommended" if o == item.get("recommended") else None), esc(o),
                                     '<span class="chip ok" title="The recommended option">recommended</span>' if o == item.get("recommended") else "")
            for o in item["options"])))
    ps = places(item)
    if ps:
        out.append('<ul class="meta links places" aria-label="Places">{}</ul>'.format("".join(
            '<li><a href="#"{}>{}</a>{}</li>'.format(attrs(class_="go-place", data_item=item_id, data_index=k), esc(place_label(pl) or "its page"),
                                                    '<span class="muted small anchor-lost"> {}</span>'.format(esc(lost_note(pl))) if pl.get("how") == "lost" else "")
            for k, pl in enumerate(ps))))
    if item.get("base"):
        out.append('<p class="meta muted small">The diff gutter shows its change against <code>{}</code>.</p>'.format(esc(item["base"])))
    on = open_on(threads, type="hitl", item=item_id)
    out.append(verdict_box(item, store.item_verdict(on), ctx))
    out.append("<h3>Comments</h3>")
    out += [thread_block(t, ctx, steps.get(t["id"])) for t in on]
    anchor = {"type": "hitl", "item": item_id, "text": (item.get("text") or "")[:200]}
    out.append(render.composer(ctx, anchor, "Comment on this item", draft=my_draft(threads, ctx.user, type="hitl", item=item_id),
                               cls="composer"))
    return detail_stamp("hitl/" + item_id, "".join(out))


# ---- a citation's card --------------------------------------------------------------------
VERDICT_LABEL = {"grounded": "Grounded", "partial": "Partly grounded", "ungrounded": "Not grounded", "unavailable": "Unavailable"}


def bib_title(title):
    """The cited paper's title from the .bib files, for the card's head when the build's bibliography has none."""
    return '<span hidden data-bib-title>{}</span>'.format(esc(title)) if title else ""


def bib_card(key, e, shown_authors=4):
    """The citation hover card's body for one bibliography entry (bib.py): title, authors, venue and year,
    DOI; `e` None: the key not in the build's bibliography."""
    k = '<code>{}</code>'.format(esc(key))
    if not e:
        return '<p>{}</p><p class="muted">Not in the bibliography of this build.</p>'.format(k)
    if e.get("text"):
        return '<p>{}</p><p class="muted small">{}</p>'.format(esc(e["text"]), k)
    authors = e.get("authors") or []
    names = ", ".join(authors[:shown_authors - 1]) + ", et al." if len(authors) > shown_authors else ", ".join(authors)
    where = ", ".join(str(x) for x in (e.get("venue"), e.get("year")) if x)
    link = ""
    if e.get("doi"):
        link = ' · <a href="https://doi.org/{0}" target="_blank" rel="noopener">doi:{0}</a>'.format(esc(e["doi"]))
    elif e.get("url"):
        link = ' · <a href="{}" target="_blank" rel="noopener">link</a>'.format(esc(e["url"]))
    return "".join([
        '<p class="cite-title">{}</p>'.format(esc(e.get("title") or key)),
        "<p>{}</p>".format(esc(names)) if names else "",
        '<p class="muted">{}</p>'.format(esc(where)) if where else "",
        '<p class="muted small">{}{}</p>'.format(k, link)])


def grounding_card(c):
    """The body of a grounding record's popover (the head and the Redo button are the page's):
    the stale note, claim, quote with its page, acceptance, explanation and date."""
    out = []
    if c.get("stale"):
        reason = c.get("stale_reason")
        out.append('<p class="gr-stale-note">{}</p>'.format(esc(
            "Claim changed since the check" if not reason or reason == "claim changed since the check"
            else reason[0].upper() + reason[1:])))
    if c.get("claim"):
        out.append("<p><b>Claim: </b>{}</p>".format(esc(c["claim"])))
    if c.get("verdict") == "unavailable":
        out.append('<p class="muted">{}</p>'.format(
            "The downloaded PDF is not the cited work; place the right one in cited_papers/."
            if c.get("paper_status") == "mismatch" else "No copy of the paper in cited_papers/."))
    elif c.get("quote"):
        out.append('<blockquote class="gr-quote">{}{}</blockquote>'.format(
            esc(c["quote"]), ' <span class="muted">(p. {})</span>'.format(esc(c["page"])) if c.get("page") else ""))
    acc = c.get("accepted")
    if acc:
        assessed = c.get("assessed")
        judged = " (the check judged it {})".format(esc(VERDICT_LABEL.get(assessed, assessed).lower())) if assessed else ""
        out.append('<p class="gr-accepted">Accepted as supported by {} on {}{}.</p>'.format(esc(acc.get("by")), esc(acc.get("date")), judged))
    if c.get("explanation"):
        out.append("<p>{}</p>".format(esc(c["explanation"])))
    if c.get("checked"):
        out.append('<p class="muted small">Checked {}</p>'.format(esc(c["checked"])))
    return "".join(out)


# ---- the plan sync icon -------------------------------------------------------------------
def plan_sync(st, project=None):
    """Beside the build's info icon (plansync.status; none without a plan_sync config):
    turning while a sync runs, a green tick when the last one went through, a warning when
    it failed; on hover what the last sync changed, or its error."""
    if not st:
        return '<span{} hidden></span>'.format(attrs(id="plan-sync", class_="status-icon", role="img", data_project=project))

    def lines(label, items):
        if not items:
            return []
        return ["{}:".format(label)] + ["• " + x for x in items[:20]] + (["… and {} more".format(len(items) - 20)] if len(items) > 20 else [])
    changes = st.get("changes") or []
    last = ""
    if st.get("finished"):
        last = "Last sync {}: ".format(render.when(st["finished"])) + (
            "{} change{}".format(len(changes), "s" if len(changes) > 1 else "") if changes else "nothing to change")
    head = {"running": "Syncing with plan tree", "ok": "Plan tree in sync", "error": "Plan tree sync failed",
            "never": "Plan tree not synced yet"}.get(st.get("state"), "Plan tree")
    text = "\n".join(x for x in [head, st.get("error") if st.get("state") == "error" else "", last] +
                     lines("Changed", changes) + lines("Skipped", st.get("skipped")) if x)
    state = st.get("state") or ""
    return '<span{}>{}</span>'.format(attrs(id="plan-sync", class_="status-icon " + state, role="img", data_state=state,
                                            title=text, aria_label=head, data_project=project),
                                      TICK if state == "ok" else WARNING if state == "error" else SYNCING)

