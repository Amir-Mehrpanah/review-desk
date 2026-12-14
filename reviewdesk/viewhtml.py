"""The page in the state the user's view holds (viewstate.py), so a reload shows the layout at once:
pane visibility and weights (as layout.js computes them), the dividers, the side tab, the toggles,
the theme, the editor font and the compile level. Mirrors js/layout.js and main.js drawList."""
import re

from . import render

PANES = ("files", "plan", "editor", "pdf", "side")
LABELS = {"files": "file explorer", "plan": "plan tree", "editor": "source editor", "pdf": "PDF",
          "side": "comments and items to decide"}
DEFAULT_VISIBLE = ("plan", "editor", "pdf", "side")
DEFAULT_WEIGHTS = {"files": 0.7, "plan": 1.1, "editor": 1.6, "pdf": 1.7, "side": 1.1}
TOGGLE_BUTTONS = (("comments-toggle", "comments", True), ("status-marks", "statusMarks", True),
                  ("grounding-toggle", "grounding", True), ("diff-bars", "diffBars", True),
                  ("diff-underline", "diffUnderline", False))
LEVELS = ("normal", "part", "alone")


def num(x):
    """A weight as JavaScript's String(x) writes it."""
    return str(int(x)) if float(x) == int(x) else repr(float(x))


def layout(view):
    """(visible panes in order, weights) as Layout.load computes them."""
    data = view.get("layout") if isinstance(view.get("layout"), dict) else {}
    vis = data.get("visible")
    visible = [p for p in PANES if p in vis] if isinstance(vis, list) else list(DEFAULT_VISIBLE)
    weights = dict(DEFAULT_WEIGHTS)
    for p in PANES:
        w = (data.get("weights") or {}).get(p) if isinstance(data.get("weights"), dict) else None
        if isinstance(w, (int, float)) and not isinstance(w, bool) and 0.01 < w < 100:
            weights[p] = w
    return visible, weights


def _tag(page, ident, change):
    """Rewrites the start tag of the element with this id: change(tag) -> tag."""
    pat = re.compile(r'<\w+\b[^>]*\bid="' + re.escape(ident) + r'"[^>]*>')
    found = pat.search(page)
    if not found:
        return page
    return page[:found.start()] + change(found.group(0)) + page[found.end():]


def _attr(tag, name, value):
    """Sets name="value" (value None: removes it); a bare name for True."""
    tag = re.sub(r'\s' + re.escape(name) + r'(="[^"]*")?(?=[\s>/])', "", tag)
    if value is None or value is False:
        return tag
    add = " " + name + ("" if value is True else '="' + render.esc(str(value)) + '"')
    return re.sub(r'(/?>)$', lambda m: add + m.group(1), tag)


def _style(tag, text):
    return _attr(tag, "style", text)


def apply(page, view):
    visible, weights = layout(view)
    for pane in PANES:
        def change(tag, pane=pane):
            tag = _attr(tag, "hidden", None if pane in visible else True)
            return _style(tag, "--grow:" + num(weights[pane]))
        page = re.sub(r'<section\b[^>]*\bdata-pane="' + pane + '"[^>]*>', lambda m: change(m.group(0)), page, count=1)
        page = re.sub(r'(<button\b[^>]*class="pane-toggle"[^>]*data-pane="' + pane + r'"[^>]*)aria-pressed="\w+"',
                      lambda m: m.group(1) + 'aria-pressed="' + ("true" if pane in visible else "false") + '"', page, count=1)
    page = _tag(page, "no-panes", lambda t: _attr(t, "hidden", None if not visible else True))
    # the dividers: one before each shown pane but the first, as Layout.drawDividers makes them
    for i in range(1, len(visible)):
        a, b = visible[i - 1], visible[i]
        now = round_half_up(100 * weights[a] / (weights[a] + weights[b]))
        bar = ('<div class="vsplit" tabindex="0" role="separator" aria-orientation="vertical" aria-label="Resize the {} and the {}"'
               ' aria-valuemin="0" aria-valuemax="100" title="Drag to resize, or focus and use the arrow keys"'
               ' data-left="{}" data-right="{}" aria-valuenow="{}"></div>').format(LABELS[a], LABELS[b], a, b, now)
        page = re.sub(r'(<section\b[^>]*\bdata-pane="' + b + '"[^>]*>)', lambda m: bar + m.group(1), page, count=1)
    # the side tab
    tab = view.get("sideTab") if view.get("sideTab") in ("hitl", "comments") else "hitl"
    for name in ("hitl", "comments"):
        on = name == tab
        page = re.sub(r'<button\b[^>]*data-tab="' + name + '"[^>]*>', lambda m, on=on: _attr(_attr(
            m.group(0), "class", "active" if on else None), "aria-selected", "true" if on else "false"), page, count=1)
    for ident, hidden in (("open-only-wrap", tab != "comments"), ("settled-wrap", tab != "hitl"),
                          ("side-list", tab != "hitl"), ("comments-pane", tab != "comments")):
        page = _tag(page, ident, lambda t, hidden=hidden: _attr(t, "hidden", True if hidden else None))
    # the toggles
    toggles = view.get("toggles") if isinstance(view.get("toggles"), dict) else {}
    for ident, name, default in TOGGLE_BUTTONS:
        on = toggles[name] if isinstance(toggles.get(name), bool) else default
        page = _tag(page, ident, lambda t, on=on: _attr(t, "aria-pressed", "true" if on else "false"))
    # the theme, the editor font and the compile level
    theme = view.get("theme") if view.get("theme") in ("light", "dark") else None
    page = page.replace('<html lang="en">', '<html lang="en" data-view="server"' + (' data-theme="' + theme + '"' if theme else "") + ">", 1)
    page = re.sub(r'(<option value=")' + (theme or "system") + '"', r'\1' + (theme or "system") + '" selected', page, count=1)
    font = view.get("editorFont")
    if isinstance(font, (int, float)) and not isinstance(font, bool) and font > 0:
        font = min(32, max(8, font))   # main.js EDITOR_FONT
        if font != 12.5:
            page = _tag(page, "editor", lambda t: _style(t, "--rd-editor-font:" + num(font) + "px"))
    level = view.get("compileLevel")
    if level in LEVELS and level != "normal":
        page = page.replace('<option value="{}" title'.format(level), '<option value="{}" selected title'.format(level), 1)
    return page


def round_half_up(x):
    return int(x + 0.5)
