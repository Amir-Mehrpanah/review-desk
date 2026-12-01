"""The source place of a comment on a PDF spot.

A comment on a PDF spot is stored with the page and point it was placed on, but
the comment belongs to the source, like every other comment: `source_of` finds,
in the bundle the spot was placed on (anchor["bundle"], else the current one),
the source line under the spot (SyncTeX inverse search) and the offset of the
spot from that line's typeset box. The result goes into the anchor as "src", a
source anchor (anchor.make: file, line, quote, context, and as its base the
bundle's copy of the file, kept in the comment store) plus dx, dy in points from
the line's nth typeset box.
The server maps it to the current text like a source comment (thread "at"),
and the page draws the pin at the line's box in the current PDF plus the offset,
so the pin follows its text through edits and rebuilds (a chapter build, too).
"""
import gzip
import json
import os

from . import anchor as anchor_mod
from . import bundle as bundle_mod
from . import store as store_mod
from . import synctex


def _index(directory):
    path = os.path.join(directory, "synctex.json.gz")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return synctex.Index(json.load(handle))
    except (OSError, ValueError, KeyError):
        return None


def source_of(data_dir, project, target):
    """The "src" of a pdf anchor, or None when its bundle or SyncTeX cannot tell."""
    directory = None
    if target.get("bundle"):
        candidate = os.path.join(data_dir, "bundles", project, target["bundle"])
        if os.path.isdir(candidate):
            directory = candidate
    if directory is None and not target.get("bundle"):
        directory = bundle_mod.current_bundle(data_dir, project)[0]
    if not directory:
        return None
    index = _index(directory)
    if index is None:
        return None
    page, x, y = int(target["page"]), float(target["x"]), float(target["y"])
    hit = index.inverse(page, x, y)
    if not hit:
        return None
    try:
        with open(os.path.join(directory, "source", hit["file"]), encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return None
    rects = index.forward(hit["file"], hit["line"])
    mine = [i for i, r in enumerate(rects) if r["page"] == page]
    if not mine:
        return None
    nth = min(mine, key=lambda i: abs(rects[i]["y"] + rects[i]["h"] / 2 - y) * 3 + abs(rects[i]["x"] - x))
    box = rects[nth]
    src = anchor_mod.make(text, hit["file"], box["line"], box["line"])
    store_mod.Store(data_dir, project).put_blob(text)
    # the offset from the line's nth box (the page counts the same boxes: SyncIndex.forward)
    src.update(dx=round(x - box["x"], 1), dy=round(y - box["y"], 1), nth=nth)
    return src


def base_of(data_dir, project, target):
    """The "src" of a pdf anchor whose src has no base (made before bases), with
    the base it was made against: its bundle's copy of the file, when making the
    anchor there again gives exactly the stored one. Else None (it stays as it is)."""
    src = target.get("src") or {}
    if not target.get("bundle") or not src.get("file"):
        return None
    path = os.path.join(data_dir, "bundles", project, target["bundle"], "source", src["file"])
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except (OSError, ValueError):
        return None
    made = anchor_mod.make(text, src["file"], src["line"], src.get("end_line") or src["line"])
    if any(made[k] != src.get(k) for k in ("line", "end_line", "quote", "before", "after")):
        return None
    store_mod.Store(data_dir, project).put_blob(text)
    return dict(src, base=made["base"], start=made["start"], end=made["end"])
