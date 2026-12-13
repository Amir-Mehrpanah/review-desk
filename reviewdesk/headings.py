"""Sectioning headings in the LaTeX sources, in document order, for placing
plan nodes that name no label.

`Index(files, read_file, main)` scans `\\chapter`, `\\section`,
`\\subsection`, `\\subsubsection` and `\\paragraph` (starred too, with an
optional short title) in every source file. Starting from the main file it
follows `\\input`, `\\include` and `\\subfile` in order, so the headings it
reaches have a document order. Files that are not reached (a paper pulled in
by a macro, an unused chapter) still have their headings, after the reached
ones.

`normalise` and `title_keys` turn a heading or a plan-node title into keys
that compare equal when they name the same section.
"""
import bisect
import functools
import re

LEVELS = {"part": -1, "chapter": 0, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}
MATCHED = ("chapter", "section", "subsection", "subsubsection", "paragraph")

_HEAD = re.compile(r"\\(part|chapter|section|subsection|subsubsection|paragraph)(?![A-Za-z@])(\*?)")
_INPUT = re.compile(r"\\(input|include|subfile)\s*\{([^{}]+)\}")
_DROP = re.compile(r"\\(?:label|ref|cref|Cref|eqref|autoref|cite[a-z]*|footnote|index|hspace|vspace)\*?"
                   r"(?:\[[^\]]*\])*\{[^{}]*\}")
_DEFINING = re.compile(r"(?:\\(?:[gex]?def|let|(?:re)?newcommand\*?|providecommand\*?|DeclareRobustCommand\*?)\s*\{?\s*)$")


def strip_comments(text):
    """Blank out % comments (not \\%), keeping every line and column."""
    out = []
    for line in text.split("\n"):
        match = re.search(r"(?<!\\)(?:\\\\)*%", line)
        out.append(line if not match else line[:match.end() - 1] + " " * (len(line) - match.end() + 1))
    return "\n".join(out)


def normalise(text):
    """Lower case, no LaTeX markup, no punctuation, single spaces."""
    s = _DROP.sub(" ", str(text))
    s = s.replace("\\&", " and ").replace("&", " and ")
    s = re.sub(r"\\[A-Za-z@]+\*?", " ", s)          # command names; their arguments stay
    s = re.sub(r"\\.", " ", s)                       # \  \, \" ...
    s = re.sub(r"[\W_]+", " ", s.lower())
    return " ".join(s.split())


def _parts(text):
    """The text and its part before a title separator (" -- ", ": ", ...)."""
    out = [text]
    for sep in (" --- ", " -- ", " \u2014 ", " \u2013 ", ": "):
        if sep in text:
            out.append(text.split(sep, 1)[0])
    return out


_NUMBER = re.compile(
    r"^\s*(?:(?:Ch(?:apter)?|Sec(?:tion)?|\u00a7|Appendix|App|Part)\.?\s*(?:[A-Z](?:\.\d+)*|[IVX]+|\d+(?:\.\d+)*)"
    r"|\d+(?:\.\d+)*|[A-Z](?:\.\d+)+)\.?(?=\s|$|:)\s*(?:p\d+(?=\s|$))?")


def split_title(title):
    """A plan-node title without its number and a leading separator:
    "1.1 Motivation" -> "Motivation", "Ch. 2 -- Method" -> "Method"."""
    title = str(title or "")
    match = _NUMBER.match(title)
    if not match:
        return title.strip()
    return re.sub(r"^\s*(?:---|--|\u2014|\u2013|-|:|\.)\s*", "", title[match.end():]).strip()


def title_keys(title):
    """-> [normalised keys]: the title without its number first, then its
    part before " -- " (or ": ")."""
    keys = []
    for part in _parts(split_title(title)):
        key = normalise(part)
        if key and key not in keys:
            keys.append(key)
    return keys


def _group(text, pos, opening, closing):
    """The balanced group starting at text[pos] == opening -> (content, end) or None."""
    if pos >= len(text) or text[pos] != opening:
        return None
    depth = 0
    for i in range(pos, min(len(text), pos + 2000)):
        ch = text[i]
        if ch == "\\":
            continue
        if ch == opening and (i == 0 or text[i - 1] != "\\"):
            depth += 1
        elif ch == closing and text[i - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[pos + 1:i], i + 1
    return None


def _skip_space(text, pos):
    while pos < len(text) and text[pos] in " \t\n":
        pos += 1
    return pos


def scan(text):
    """Events of one file in order: ("heading", line, level, starred, title, short)
    and ("input", line, target).  Memoized by the text; every call gets its own list."""
    return list(_scan(text))


@functools.lru_cache(maxsize=512)
def _scan(text):
    clean = strip_comments(text)
    starts = [0] + [m.end() for m in re.finditer("\n", clean)]

    def line_of(pos):
        return bisect.bisect_right(starts, pos)

    def defined(match):                               # \def\section..., \renewcommand{\appendix}...
        return bool(_DEFINING.search(clean[max(0, match.start() - 40):match.start()])) or \
            clean[match.end():match.end() + 1] == "}"

    events = []
    for match in _HEAD.finditer(clean):
        if defined(match):
            continue
        pos = _skip_space(clean, match.end())
        short = None
        opt = _group(clean, pos, "[", "]")
        if opt:
            short, pos = opt
            pos = _skip_space(clean, pos)
        arg = _group(clean, pos, "{", "}")
        if not arg or "#" in arg[0]:
            continue                                  # a definition, not a heading
        events.append((match.start(), ("heading", line_of(match.start()), match.group(1), bool(match.group(2)),
                                       " ".join(arg[0].split()), " ".join(short.split()) if short else None)))
    for match in _INPUT.finditer(clean):
        events.append((match.start(), ("input", line_of(match.start()), match.group(2).strip())))
    events.sort(key=lambda e: e[0])
    return tuple(e[1] for e in events)


class Index:
    """All headings of the sources; see the module docstring.

    Each heading is a dict: file, line, level, starred, title, short, keys
    (normalised whole titles), parts (keys of the parts before a separator),
    order (document order; reached headings first), reached.
    """

    def __init__(self, files, read_file, main=None):
        self._read = read_file
        self._events = {}
        self.files = list(dict.fromkeys(list(files or []) + ([main] if main else [])))
        self.includes = {}                            # file -> files it inputs, in order
        self.entry = {}                               # file -> the heading in force where it is first input
        self.headings = []
        reached = []
        if main and self._read(main) is not None:
            self._walk(main, reached, set(), 0)
        seen = {h["file"] + ":" + str(h["line"]) for h in reached}
        rest = []
        for name in self.files:
            if self._read(name) is None:
                continue
            for event in self._file_events(name):
                if event[0] == "heading" and name + ":" + str(event[1]) not in seen:
                    rest.append(self._heading(name, event, False))
        self.headings = reached + rest
        for order, heading in enumerate(self.headings):
            heading["order"] = order
        self._by_file = {}
        for heading in self.headings:
            self._by_file.setdefault(heading["file"], []).append(heading)

    # -- reading -------------------------------------------------------------
    def _file_events(self, name):
        if name not in self._events:
            text = self._read(name)
            self._events[name] = scan(text) if text is not None else []
        return self._events[name]

    def _resolve_input(self, target):
        target = target.strip().strip('"')
        candidates = [target] if target.endswith(".tex") else [target + ".tex", target]
        for cand in candidates:
            while cand.startswith("./"):
                cand = cand[2:]
            if self._read(cand) is not None:
                return cand
        return None

    def _heading(self, name, event, reached):
        _, line, level, starred, title, short = event
        keys, parts = [], []
        for text in (title, short):
            if not text:
                continue
            pieces = _parts(text)
            for i, piece in enumerate(pieces):
                key = normalise(piece)
                if key:
                    (keys if i == 0 else parts).append(key)
        return {"file": name, "line": line, "level": level, "starred": starred, "title": title, "short": short,
                "keys": list(dict.fromkeys(keys)), "parts": [p for p in dict.fromkeys(parts) if p not in keys],
                "reached": reached}

    def _walk(self, name, out, stack, depth):
        if name in stack or depth > 30:
            return
        stack = stack | {name}
        children = self.includes.setdefault(name, [])
        for event in self._file_events(name):
            if event[0] == "heading":
                out.append(self._heading(name, event, True))
            elif event[0] == "input":
                child = self._resolve_input(event[2])
                if child:
                    if child not in children:
                        children.append(child)
                    if child not in self.entry:
                        self.entry[child] = out[-1] if out else None
                    self._walk(child, out, stack, depth + 1)

    # -- queries ---------------------------------------------------------------
    def closure(self, name):
        """The file and every file it inputs, recursively."""
        out, todo = [], [name]
        while todo:
            f = todo.pop(0)
            if f in out:
                continue
            out.append(f)
            todo.extend(self.includes.get(f, []))
        return out

    def containing(self, name, line):
        """The last heading in `name` at or before `line`, else None."""
        best = None
        for h in self._by_file.get(name, []):
            if h["line"] <= line:
                best = h
        return best

    def section_at(self, name, line):
        """The heading whose section holds `line` of `name` in the document: the
        last heading of the file at or before the line, else the heading in force
        where the file is first input (None for neither)."""
        return self.containing(name, line) or self.entry.get(name)

    def enclosing(self, heading):
        """The heading whose section holds `heading` (one level up), else None:
        in document order for a reached heading, in its file for another."""
        rank = LEVELS[heading["level"]]
        if heading["reached"]:
            before = [h for h in self.headings[:heading["order"]] if h["reached"]]
        else:
            before = [h for h in self._by_file.get(heading["file"], []) if h["line"] < heading["line"]]
        for h in reversed(before):
            if LEVELS[h["level"]] < rank:
                return h
        return None

    def extent(self, heading):
        """The headings inside `heading`'s section, in document order."""
        if not heading["reached"]:
            inside = []
            for h in self._by_file.get(heading["file"], []):
                if h["line"] > heading["line"]:
                    if LEVELS[h["level"]] <= LEVELS[heading["level"]]:
                        break
                    inside.append(h)
            return inside
        inside = []
        for h in self.headings[heading["order"] + 1:]:
            if not h["reached"] or LEVELS[h["level"]] <= LEVELS[heading["level"]]:
                break
            inside.append(h)
        return inside

    def in_files(self, names):
        names = set(names)
        return [h for h in self.headings if h["file"] in names]
