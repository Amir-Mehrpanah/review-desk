"""Read a human-in-the-loop file: the reviewer's action points, by section.

A `.json` file follows docs/hitl-format.md: it is validated (`HitlError`
names the item) and each `where` place with an `anchor` is located in the
sources at publish (`resolve`). Any other file is the plain text format,
as written by hand:

    3. Decide
    1. Decide p47, the sentence ... (chapters/background/optimization.tex:8-23).
       - an indented note under the item
    2. Decide p48, ...

A numbered line that starts the file or follows a blank line is a section
heading; the numbered lines after it are its items; an indented line belongs to
the item above it; an unindented `- ` line directly under a heading is a note of
the section. Each item gets the id "<section>.<item>", the PDF pages named as
`p43`, `pp42-44` or `p45-46`, and its source references `path.tex:10-11, 20`.

The numbers are optional. Without them:

    Section 2.2
      an indented note of the section
    - Decide p47, the sentence ... (chapters/background/optimization.tex:8-23).
      - an indented note under the item

A line without a number that starts the file or follows a blank line is a
section heading, and each unindented `- ` line under it is an item. Such an
item's id is a hash of its text, so reordering the file changes no id.
"""
import hashlib
import json
import os
import re

from . import anchor as anchor_mod
from . import journal as journal_mod
from . import util

KINDS = ("review", "decide", "approve", "check", "mark")


class HitlError(Exception):
    pass

_NUM = re.compile(r"^(\d+)\.\s+(.*)$")
_PAGES = re.compile(r"\bpp?\.?\s?(\d{1,4})(?:\s?-\s?(\d{1,4}))?\b")
_REF = re.compile(
    r"([A-Za-z0-9_][\w./+-]*\.(?:tex|bib|sty|cls|txt|md))"
    r"(?::(\d+(?:-\d+)?(?:,\s*\d+(?:-\d+)?)*))?")


def parse_refs(text):
    refs = []
    for match in _REF.finditer(text):
        lines = []
        for piece in (match.group(2) or "").split(","):
            piece = piece.strip()
            if not piece:
                continue
            a, _, b = piece.partition("-")
            lines.append([int(a), int(b or a)])
        refs.append({"file": match.group(1), "lines": lines})
    return refs


def parse_pages(text):
    match = _PAGES.search(text)
    if not match:
        return None
    first = int(match.group(1))
    last = int(match.group(2) or first)
    return [first, max(first, last)]


def parse(text):
    """-> {"sections": [{number, title, notes, items: [id...]}], "items": [item...]}"""
    sections, items = [], []
    section, item = None, None
    blank_before = True
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not line.strip():
            blank_before = True
            item = None
            continue
        match = _NUM.match(line)
        plain = not match and line[:1] not in " \t"
        bullet = plain and line.startswith("- ")
        if blank_before and (match or (plain and not bullet)):
            section = {"number": int(match.group(1)) if match else len(sections) + 1,
                       "title": (match.group(2) if match else line).strip(),
                       "plain": not match, "notes": [], "items": [], "line": number}
            sections.append(section)
            item = None
        elif section is not None and (match or (bullet and section["plain"])):
            body = (match.group(2) if match else line[2:]).strip()
            item = {
                "id": ("{}.{}".format(section["number"], match.group(1)) if match
                       else hashlib.sha1(body.encode("utf-8")).hexdigest()[:8]),
                "plain": not match,
                "section": section["number"],
                "section_title": section["title"],
                "number": int(match.group(1)) if match else len(section["items"]) + 1,
                "text": body,
                "notes": [],
                "line": number,
            }
            items.append(item)
            section["items"].append(item["id"])
        elif line[:1] in " \t" and item is not None:
            item["notes"].append(re.sub(r"^\s*(-\s*)?", "", line))
        elif section is not None:
            section["notes"].append(re.sub(r"^\s*(-\s*)?", "", line))
            item = None
        blank_before = False
    for entry in items:
        everything = " ".join([entry["text"]] + entry["notes"])
        entry["pages"] = parse_pages(entry["text"]) or parse_pages(everything)
        entry["refs"] = parse_refs(entry["text"]) or parse_refs(everything)
        entry["kind"] = entry["text"].split(None, 1)[0].rstrip(":,").lower() if entry["text"] else ""
    return {"sections": sections, "items": items}


def load(path):
    """The file at `path`: JSON by docs/hitl-format.md when it ends in .json,
    else the text format. Raises HitlError for an invalid JSON file."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    if os.path.splitext(path)[1].lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError as error:
            raise HitlError("{} is not valid JSON: {}".format(os.path.basename(path), error))
        return parse_json(data)
    return parse(text)


# ---- the JSON format -------------------------------------------------------------
def _strings(value, what, where):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise HitlError("{}: {} must be a list of strings".format(where, what))
    return list(value)


def _lines(value, where):
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) != 2 or not all(isinstance(v, int) and v > 0 for v in value)
            or value[0] > value[1]):
        raise HitlError("{}: lines must be [first, last], whole numbers from 1".format(where))
    return list(value)


def parse_json(data):
    """Validate a hitl JSON document and bring it to the bundle's shape:
    -> {"notes", "sections": [{number, title, notes, items: [id...]}],
        "items": [{id, kind, text, notes, where, base, options, recommended,
                   section, section_title, number, pages, refs}]}"""
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        raise HitlError('the hitl file needs an object with a "sections" list')
    sections, items, seen = [], [], {}
    for s_index, raw_section in enumerate(data["sections"], 1):
        label = "section {}".format(s_index)
        if not isinstance(raw_section, dict):
            raise HitlError("{} is not an object".format(label))
        title = raw_section.get("title")
        if not isinstance(title, str) or not title.strip():
            raise HitlError('{}: missing required field "title"'.format(label))
        if not isinstance(raw_section.get("items", []), list):
            raise HitlError("{} ({}): items must be a list".format(label, title))
        section = {"number": s_index, "title": title.strip(), "plain": True,
                   "notes": _strings(raw_section.get("notes"), "notes", label), "items": []}
        sections.append(section)
        for i_index, raw in enumerate(raw_section.get("items", []), 1):
            where = "{} item {}".format(label, i_index)
            if not isinstance(raw, dict):
                raise HitlError("{} is not an object".format(where))
            if isinstance(raw.get("id"), str) and raw["id"].strip():
                where = 'item "{}" ({})'.format(raw["id"], where)
            for field in ("id", "kind", "text"):
                if not isinstance(raw.get(field), str) or not raw[field].strip():
                    raise HitlError('{}: missing required field "{}"'.format(where, field))
            item_id = raw["id"].strip()
            if not re.fullmatch(r"[\w.:-]{1,40}", item_id):
                raise HitlError("{}: the id must be a slug (letters, digits, . _ : -), at most 40 characters".format(where))
            if item_id in seen:
                raise HitlError('{}: duplicate id, also used by {}'.format(where, seen[item_id]))
            seen[item_id] = "section {} item {}".format(s_index, i_index)
            if raw["kind"] not in KINDS:
                raise HitlError("{}: kind must be one of {}".format(where, ", ".join(KINDS)))
            places = []
            if not isinstance(raw.get("where", []), list):
                raise HitlError("{}: where must be a list".format(where))
            for p_index, place in enumerate(raw.get("where", []), 1):
                at = "{}, where {}".format(where, p_index)
                if not isinstance(place, dict) or not isinstance(place.get("file"), str) or not place["file"].strip():
                    raise HitlError('{}: missing required field "file"'.format(at))
                name = place["file"].strip()
                entry = {"file": name[2:] if name.startswith("./") else name, "lines": _lines(place.get("lines"), at)}
                if place.get("anchor") is not None:
                    if not isinstance(place["anchor"], str) or not place["anchor"].strip():
                        raise HitlError("{}: anchor must be a non-empty string".format(at))
                    entry["anchor"] = place["anchor"]
                if place.get("page") is not None:
                    if not isinstance(place["page"], int) or place["page"] < 1:
                        raise HitlError("{}: page must be a whole number from 1".format(at))
                    entry["page"] = place["page"]
                entry["how"] = "lines" if entry["lines"] else "file"
                places.append(entry)
            for field in ("base", "recommended"):
                if raw.get(field) is not None and not isinstance(raw[field], str):
                    raise HitlError("{}: {} must be a string".format(where, field))
            item = {"id": item_id, "kind": raw["kind"], "text": raw["text"].strip(),
                    "notes": _strings(raw.get("notes"), "notes", where), "where": places,
                    "base": raw.get("base") or None,
                    "options": _strings(raw.get("options"), "options", where),
                    "recommended": raw.get("recommended") or None,
                    "plain": True, "section": s_index, "section_title": section["title"],
                    "number": i_index}
            _derive(item)
            items.append(item)
            section["items"].append(item_id)
    return {"notes": _strings(data.get("notes"), "notes", "the file"), "sections": sections, "items": items}


def _derive(item):
    """`refs` and `pages` (the shape the text format gives) from `where`;
    a lost place gives its file only."""
    item["refs"] = [{"file": w["file"], "lines": [w["lines"]] if w["lines"] else []} for w in item["where"]]
    pages = [w["page"] for w in item["where"] if w.get("page") and w.get("how") != "lost"]
    item["pages"] = [min(pages), max(pages)] if pages else None


class Places:
    """The resolved positions of the hitl places, kept in <data>/review/<project>/hitl-places.json:
    {"<item id>#<place index>": {file, base, start, end, anchor, lost?}}. `base` is the blob id of
    the file text the character range [start, end) is in; later the range follows the text through
    the edit journal (journal.map_through), exactly as a comment anchor does. A record is made by
    one verbatim search of the anchor (in the current text, or failing that in a version the
    journal recorded, which is then carried to the current text); after that nothing is searched
    while the anchor string of the hitl file stays the same."""

    def __init__(self, data_dir, project):
        self.journal = journal_mod.Journal(data_dir, util.safe_name(project))
        self.root = self.journal.dir
        self.path = os.path.join(self.root, "hitl-places.json")
        self.records = util.read_json(self.path, {})
        self.dirty = False

    def save(self):
        if self.dirty:
            os.makedirs(self.root, exist_ok=True)
            util.write_json(self.path, self.records)
            self.dirty = False

    def _blob(self, sha):
        try:
            with open(os.path.join(self.root, "blobs", sha), encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError:
            return None

    def _carry(self, record, text):
        """(start, end) of the record's range in `text`, journal.DELETED, or None (no recorded
        edits lead from its version to `text`)."""
        now = anchor_mod.text_id(text)
        if record["base"] == now:
            return record["start"], record["end"]
        # a write the desk did not see is journaled first, so the chain holds (as Store.locate)
        self.journal.reconcile(record["file"], text, base=record["base"])
        chain = self.journal.chain(record["file"], record["base"], now)
        return None if chain is None else journal_mod.map_through(record["start"], record["end"], chain)

    def _recover(self, file, words, text):
        """A record from the newest recorded version of `file` that holds `words` exactly once and
        leads through the journal to `text` with some of the range surviving; else None."""
        seen = set()
        for entry in reversed(self.journal.entries(file)):
            sha = entry["before"]
            if sha in seen:
                continue
            seen.add(sha)
            old = self._blob(sha)
            if old is None or old.count(words) != 1:
                continue
            at = old.find(words)
            record = {"file": file, "base": sha, "start": at, "end": at + len(words), "anchor": words}
            mapped = self._carry(record, text)
            if mapped is not None and mapped != journal_mod.DELETED:
                return record
        return None

    def locate(self, item_id, index, place, text):
        """(start, end) of the place in `text`, or ("lost", why); keeps the record."""
        key = "{}#{}".format(item_id, index)
        words = place["anchor"]
        record = self.records.get(key)
        if record and (record.get("anchor") != words or record.get("file") != place["file"]):
            record = None
        if record is None:
            hits = text.count(words)
            if hits == 1:
                at = text.find(words)
                record = {"file": place["file"], "base": anchor_mod.text_id(text), "start": at,
                          "end": at + len(words), "anchor": words}
            elif hits == 0:
                record = self._recover(place["file"], words, text)
            if record is None:
                self.records.pop(key, None)
                self.dirty = True
                return "lost", "not found" if not hits else "ambiguous"
        elif record.get("lost"):
            return "lost", "deleted"
        mapped = self._carry(record, text)
        if mapped is None:
            return "lost", "no recorded edits"
        if mapped == journal_mod.DELETED:
            self.records[key] = dict(record, lost=True)
            self.dirty = True
            return "lost", "deleted"
        new = dict(record, base=anchor_mod.text_id(text), start=mapped[0], end=mapped[1])
        if new != self.records.get(key):
            self.journal.put_blob(text)  # the base text, so a later unseen write can be diffed from it
            self.records[key] = new
            self.dirty = True
        return mapped


def resolve(data, read_source, places=None):
    """Place each `where` place that has an anchor: `read_source(file)` -> text
    or None. Nothing is searched for beyond the anchor's verbatim text.

    Without `places` (a Places), an anchor that occurs exactly once in its file sets lines to
    [its line, its line + (last - first of the stated lines)] (without stated lines, the
    anchor's own lines), `how` to "anchor" and `anchor_status` to "found". With `places`, the
    place is found by that search once and then followed through the edit journal (Places), so a
    rewritten sentence keeps its place; its lines are those of the followed range, `anchor_status`
    "found". Otherwise the anchor is lost: `how` is "lost", `anchor_status` says why
    ("no file", "not found", "ambiguous", "deleted", "no recorded edits"), the stated lines move
    to `stated_lines` (information only) and `lines` is None, so the place is not placed at all.
    -> warnings, one string each."""
    warnings = []
    for item in data["items"]:
        for index, place in enumerate(item.get("where", [])):
            if "anchor" not in place:
                continue
            short = " ".join(place["anchor"].split())[:60]
            text = read_source(place["file"])
            if places is not None and text is not None:
                found = places.locate(item["id"], index, place, text)
                if found[0] != "lost":
                    starts = anchor_mod._line_starts(text)
                    first = anchor_mod._line_of(starts, found[0])
                    last = anchor_mod._line_of(starts, max(found[1] - 1, found[0]))
                    place["anchor_status"] = "found"
                    if place["lines"] and place["lines"][0] != first:
                        place["moved_from"] = place["lines"]
                    place["lines"] = [first, last]
                    place["how"] = "anchor"
                    continue
                place["anchor_status"] = found[1]
                place["stated_lines"], place["lines"], place["how"] = place["lines"], None, "lost"
                warnings.append('item "{}": anchor lost: anchor "{}" {} in {}'.format(
                    item["id"], short, found[1], place["file"]))
                continue
            hits = anchor_mod.occurrences(text, place["anchor"]) if text is not None else []
            if len(hits) == 1:
                first = hits[0][0]
                span = place["lines"][1] - place["lines"][0] if place["lines"] else hits[0][1] - hits[0][0]
                place["anchor_status"] = "found"
                if place["lines"] and place["lines"][0] != first:
                    place["moved_from"] = place["lines"]
                place["lines"] = [first, first + span]
                place["how"] = "anchor"
                continue
            place["anchor_status"] = "no file" if text is None else "not found" if not hits else "ambiguous"
            place["stated_lines"], place["lines"], place["how"] = place["lines"], None, "lost"
            warnings.append('item "{}": anchor lost: {}'.format(item["id"], (
                "{} is not among the sources".format(place["file"]) if text is None else
                'anchor "{}" {} in {}'.format(short, "not found" if not hits else "found {} times".format(len(hits)),
                                              place["file"]))))
        if "where" in item:
            _derive(item)
    return warnings
