"""Changed lines of a file against an older version, as hunks for the diff gutter
(like VS Code's): the hunks of git's own diff (`git diff --no-index -U0` of the two
texts in temporary files), with Python difflib only when git cannot be run.

A hunk is
    {"kind": "modified" | "added" | "deleted",
     "start": first line of the hunk in the new text (1-based),
     "count": how many new lines it covers (0 for a deletion),
     "old_start": first line in the old text, "old": [old lines], "new": [new lines]}

A deletion has no new lines; its `start` is the line the removed lines stood
before (one past the last line when they were at the end).

A modified hunk also has "old_spans" and "new_spans": per old / new line, the
[start, end) character ranges that changed within it (word level, like VS Code's
stronger highlight), in UTF-16 code units so the browser can slice its strings.
"""
import difflib
import os
import re
import subprocess
import tempfile

KINDS = {"replace": "modified", "insert": "added", "delete": "deleted"}
HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
TOKEN = re.compile(r"\w+|\n|[^\S\n]+|[^\w\s]")   # words, a newline, other whitespace, one punctuation mark
MAX_TOKENS = 4000                                   # bigger hunks get no word spans (SequenceMatcher is quadratic)


def lines(text):
    """Text -> its lines; a final newline does not make an extra empty line."""
    if not text:
        return []
    out = text.split("\n")
    if out[-1] == "":
        out.pop()
    return out


def _hunk(old, new, i1, i2, j1, j2):
    kind = "modified" if i2 > i1 and j2 > j1 else "added" if j2 > j1 else "deleted"
    hunk = {"kind": kind, "start": j1 + 1, "count": j2 - j1, "old_start": i1 + 1,
            "old": old[i1:i2], "new": new[j1:j2]}
    if kind == "modified":
        hunk["old_spans"], hunk["new_spans"] = spans(hunk["old"], hunk["new"])
    return hunk


def _git_ranges(old, new):
    """[(i1, i2, j1, j2)] of the changed line ranges (0-based, end exclusive) from
    git's diff of the two line lists, or None when git cannot give them."""
    with tempfile.TemporaryDirectory(prefix="rd-diff-") as tmp:
        paths = []
        for name, body in (("old", old), ("new", new)):
            path = os.path.join(tmp, name)
            with open(path, "wb") as handle:
                handle.write("".join(x + "\n" for x in body).encode("utf-8", errors="surrogatepass"))
            paths.append(path)
        try:
            proc = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--no-index", "-U0", "--no-color",
                                   "--no-ext-diff", "--no-textconv", "--text", "--"] + paths,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=tmp,
                                  env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1"), timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
    if proc.returncode not in (0, 1):
        return None
    out = []
    for m in HEADER.finditer(proc.stdout.decode("utf-8", errors="replace")):
        a, b = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))
        c, d = int(m.group(3)), 1 if m.group(4) is None else int(m.group(4))
        i1 = a if b == 0 else a - 1          # a count of 0: git names the line before the gap
        j1 = c if d == 0 else c - 1
        out.append((i1, i1 + b, j1, j1 + d))
    if proc.returncode == 1 and not out:
        return None
    return out


def _difflib_ranges(old, new):
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def hunks(old_text, new_text):
    """`old_text` None: the file is new, every line is added."""
    old, new = lines(old_text), lines(new_text)
    if old == new:
        return []
    ranges = _git_ranges(old, new)
    if ranges is None:
        ranges = _difflib_ranges(old, new)
    return [_hunk(old, new, *r) for r in ranges]


def _utf16(text, index):
    """A character index of `text` -> the same place in UTF-16 code units."""
    return index + sum(1 for ch in text[:index] if ord(ch) > 0xFFFF)


def _per_line(tokens, changed, count):
    """Changed token indices -> per line, merged [start, end) character ranges."""
    out = [[] for _ in range(count)]
    texts = [""] * count
    line, col = 0, 0
    for k, tok in enumerate(tokens):
        if tok == "\n":
            line, col = line + 1, 0
            continue
        if k in changed:
            ranges = out[line]
            if ranges and (ranges[-1][1] == col or texts[line][ranges[-1][1]:col].isspace()):
                ranges[-1][1] = col + len(tok)          # join spans parted only by whitespace
            else:
                ranges.append([col, col + len(tok)])
        texts[line] += tok
        col += len(tok)
    return [[[_utf16(texts[i], a), _utf16(texts[i], b)] for a, b in r] for i, r in enumerate(out)]


def spans(old, new):
    """The changed character ranges within the old and new lines of a modified hunk:
    a token diff (words, punctuation, whitespace) of the joined lines."""
    a, b = TOKEN.findall("\n".join(old)), TOKEN.findall("\n".join(new))
    if len(a) + len(b) > MAX_TOKENS:
        return [[] for _ in old], [[] for _ in new]
    gone, came = set(), set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            gone.update(range(i1, i2))
            came.update(range(j1, j2))
    return _per_line(a, gone, len(old)), _per_line(b, came, len(new))


class Mismatch(ValueError):
    """A hunk does not fit the texts it is applied to (`hunk`: which)."""

    def __init__(self, message, hunk):
        ValueError.__init__(self, message)
        self.hunk = hunk


def _keep_ends(text):
    """Text -> its lines split at "\\n" only, each keeping its "\\n"."""
    parts = (text or "").split("\n")
    out = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def _bare(line):
    return line[:-1] if line.endswith("\n") else line


def apply_hunks(base_text, work_text, hunks):
    """`base_text` with these hunks applied, the new lines taken from `work_text`
    (for Commit: base is the file at HEAD, work the working-tree file).

    Each hunk must still fit both: the base has its old lines at `old_start`, the
    work text has its new lines at `start`, and the lines just around it in the
    work text are the base's lines around the old ones. Otherwise Mismatch.
    """
    base, work = _keep_ends(base_text), _keep_ends(work_text)
    base_bare, work_bare = [_bare(x) for x in base], [_bare(x) for x in work]
    for hunk in sorted(hunks, key=lambda x: x["old_start"], reverse=True):
        o, n, old, new = hunk["old_start"] - 1, hunk["start"] - 1, hunk["old"], hunk["new"]
        if o < 0 or n < 0 or base_bare[o:o + len(old)] != old:
            raise Mismatch("HEAD no longer has the old lines at line {}".format(o + 1), hunk)
        if work_bare[n:n + len(new)] != new:
            raise Mismatch("the file does not have these lines at line {}".format(n + 1), hunk)
        before = o == 0 or (n > 0 and work_bare[n - 1] == base_bare[o - 1])
        end = o + len(old)
        after = end >= len(base) or (n + len(new) < len(work) and work_bare[n + len(new)] == base_bare[end])
        if not (before and after):
            raise Mismatch("the file changed around line {}".format(n + 1), hunk)
        base[o:end] = work[n:n + len(new)]
    for i in range(len(base) - 1):          # a former last line without "\n" that is no longer last
        if not base[i].endswith("\n"):
            base[i] += "\n"
    return "".join(base)


def reverse(hunk):
    """A hunk of old -> new as the hunk of new -> old: apply_hunks(work, base,
    [reverse(h)]) puts the base's lines back in the work text (Discard)."""
    return {"start": hunk["old_start"], "old_start": hunk["start"], "old": hunk["new"], "new": hunk["old"]}
