"""A viewer's state kept by the server: layout, open file, toggles ... so a reload is rendered in its final state.

Per (user, project): <data>/review/<project>/viewers/<user>.json; per user for all projects
(theme, editor font, last project): <data>/viewers/<user>.json. GET ui/state answers both as
one object; POST ui/state merges the posted keys, shallow, per top-level key (a null value
removes the key). Keys outside KEYS and values of the wrong type are a ViewError (a 400).
"""
import json
import os
import threading

from . import util

MAX_BYTES = 64 * 1024
_LOCK = threading.Lock()
PROJECT_KEYS = ("layout", "place", "sideTab", "toggles", "compileLevel")
GLOBAL_KEYS = ("theme", "editorFont", "project")
TOGGLES = ("comments", "diffBars", "diffUnderline", "statusMarks", "grounding")
PLACE_STR = ("file",)
PDF_NUM = ("page", "scale", "top", "offset", "zoom", "left")
PLACE_ANY = ("cursor", "scroll", "sel", "listScroll")


class ViewError(ValueError):
    pass


def _str(value, what, limit=300):
    if not isinstance(value, str) or len(value) > limit:
        raise ViewError("{} must be a string of at most {} characters".format(what, limit))
    return value


def _num(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > 1e12:
        raise ViewError("{} must be a number".format(what))
    return value


def _plain(value, what, depth=4):
    """Numbers, strings, booleans, null, and lists / objects of them, of bounded depth."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _str(value, what, 2000)
    if depth and isinstance(value, list) and len(value) <= 200:
        return [_plain(v, what, depth - 1) for v in value]
    if depth and isinstance(value, dict) and len(value) <= 100:
        return {_str(k, what, 100): _plain(v, what, depth - 1) for k, v in value.items()}
    raise ViewError("{} is too deep or too long".format(what))


def _list_str(value, what, count=200):
    if not isinstance(value, list) or len(value) > count:
        raise ViewError("{} must be a list of at most {}".format(what, count))
    return [_str(v, what) for v in value]


def _dict(value, what):
    if not isinstance(value, dict):
        raise ViewError("{} must be an object".format(what))
    return value


def check(key, value):
    """The value of one key, checked (and copied); ViewError when it is not what the key holds."""
    if key == "layout":
        v = _dict(value, key)
        out = {}
        if "visible" in v:
            out["visible"] = _list_str(v["visible"], "layout.visible", 32)
        if "weights" in v:
            w = _dict(v["weights"], "layout.weights")
            if len(w) > 32:
                raise ViewError("layout.weights is too long")
            out["weights"] = {_str(k, "layout.weights", 40): _num(x, "layout.weights") for k, x in w.items()}
        return out
    if key == "place":
        v = _dict(value, key)
        out = {}
        for k, x in v.items():
            if k in PLACE_STR:
                out[k] = None if x is None else _str(x, "place." + k)
            elif k == "tabs":
                out[k] = _list_str(x, "place.tabs")
            elif k in PLACE_ANY:
                out[k] = _plain(x, "place." + k)
            elif k == "pdf":
                p = _dict(x, "place.pdf")
                out[k] = {n: _num(p[n], "place.pdf." + n) for n in PDF_NUM if n in p}
                if "fitWidth" in p:
                    if not isinstance(p["fitWidth"], bool):
                        raise ViewError("place.pdf.fitWidth must be true or false")
                    out[k]["fitWidth"] = p["fitWidth"]
            else:
                raise ViewError("unknown place key: " + k[:40])
        return out
    if key == "toggles":
        v = _dict(value, key)
        out = {}
        for k, x in v.items():
            if k not in TOGGLES or not isinstance(x, bool):
                raise ViewError("toggles: {} must be one of {} with true or false".format(k[:40], ", ".join(TOGGLES)))
            out[k] = x
        return out
    if key in ("sideTab", "compileLevel", "theme", "project"):
        return _str(value, key, 100)
    if key == "editorFont":
        return _num(value, key) if not isinstance(value, str) else _str(value, key, 100)
    raise ViewError("unknown key: " + key[:40])


def _merge(old, posted, allowed):
    new = dict(old)
    for key, value in posted.items():
        if key not in allowed:
            continue
        if value is None:
            new.pop(key, None)
        else:
            new[key] = check(key, value)
    if len(json.dumps(new, ensure_ascii=False)) > MAX_BYTES:
        raise ViewError("the state is larger than {} KB".format(MAX_BYTES // 1024))
    return new


def _paths(data_dir, project, user):
    name = util.safe_name(user) + ".json"
    return (os.path.join(data_dir, "review", util.safe_name(project), "viewers", name),
            os.path.join(data_dir, "viewers", name))


def read(data_dir, project, user):
    mine, every = _paths(data_dir, project, user)
    out = dict(util.read_json(every) or {})
    out.update(util.read_json(mine) or {})
    return out


def update(data_dir, project, user, posted):
    """Merge `posted` (an object of keys) into the user's state, validated as a whole before anything is written."""
    if not isinstance(posted, dict):
        raise ViewError("expected an object")
    for key in posted:
        if key not in PROJECT_KEYS and key not in GLOBAL_KEYS:
            raise ViewError("unknown key: " + str(key)[:40])
    mine, every = _paths(data_dir, project, user)
    with _LOCK:   # the server threads post concurrently (toggle, place, beacon): read-merge-write one at a time, or an update is lost
        new_mine = _merge(util.read_json(mine) or {}, posted, PROJECT_KEYS)
        new_every = _merge(util.read_json(every) or {}, posted, GLOBAL_KEYS)
        if any(k in posted for k in PROJECT_KEYS):
            util.write_json(mine, new_mine)
        if any(k in posted for k in GLOBAL_KEYS):
            util.write_json(every, new_every)


def reads(data_dir, project, user):
    """thread id -> id of the last message the user saw (mark_read)."""
    got = (util.read_json(_paths(data_dir, project, user)[0]) or {}).get("reads")
    return got if isinstance(got, dict) else {}


def mark_read(data_dir, project, user, threads):
    """Record that the user saw `threads` up to their last message, in the project's viewer
    state (key "reads", server side only: not in KEYS). -> the user's reads."""
    mine = _paths(data_dir, project, user)[0]
    seen = {t["id"]: t["messages"][-1]["id"] for t in threads if t.get("messages")}
    with _LOCK:
        state = util.read_json(mine) or {}
        old = state.get("reads") if isinstance(state.get("reads"), dict) else {}
        new = dict(old, **seen)
        if new != old:
            state["reads"] = new
            util.write_json(mine, state)
        return new
