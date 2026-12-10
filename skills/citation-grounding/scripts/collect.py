#!/usr/bin/env python3
"""List the citations in LaTeX files, one item per (cite, key).

usage: collect.py SCOPE... [--root R] [--latex L] [--bib B] [--out FILE]
  SCOPE  a .tex path (relative to the LaTeX root, or absolute), optionally with a line range:
         chapters/introduction.tex  or  chapters/introduction.tex:20-45

Output JSON: {"citations": [{id, file, line, anchor, key, claim, claim_sha256}],
              "placeholders": [{file, line, key, anchor}],     keys starting with todo/TODO
              "unknown_keys": [key, ...]}                       cited but not in the bib
Commented-out text (after an unescaped %) is ignored. `claim` is the sentence holding the cite,
verbatim LaTeX with runs of whitespace collapsed to one space. `anchor` and `claim` keep the key
lists as written; `id` and `claim_sha256` are computed with every \cite key list emptied
(common.cite_free), so editing a key list leaves the other keys' records current.
"""
import argparse
import bisect
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

CITE = common.CITE
ABBREV = {"e.g", "i.e", "al", "cf", "vs", "fig", "figs", "eq", "eqs", "sec", "secs", "ch",
          "chap", "ref", "refs", "resp", "approx", "no", "nos", "vol", "pp", "p", "thm", "def"}
STRUCT = re.compile(r"\\(?:chapter|section|subsection|subsubsection|paragraph|subparagraph|"
                    r"caption|label|begin|end|item)\b\*?(?:\[[^\]]*\])?(?:\{[^}]*\})?")


def blank_comments(text):
    """Replace every comment (unescaped % to end of line) by spaces, keeping offsets."""
    def repl(line):
        m = re.search(r"(?<!\\)%", line)
        return line if not m else line[:m.start()] + " " * (len(line) - m.start())
    return "\n".join(repl(line) for line in text.split("\n"))


def _is_terminator(text, i):
    """True when text[i] in .?! ends a sentence: followed by whitespace/end, not an abbreviation."""
    if text[i] not in ".?!":
        return False
    j = i + 1
    while j < len(text) and text[j] in "'\")}":
        j += 1
    if j < len(text) and not text[j].isspace():
        return False
    if text[i] == ".":
        m = re.search(r"([A-Za-z.]+)$", text[max(0, i - 12):i])
        word = (m.group(1) if m else "").lower().strip(".")
        if word in ABBREV or (len(word) == 1 and word.isalpha() and word.isupper()):
            return False
        if m and len(m.group(1)) == 1 and m.group(1).isupper():
            return False
    return True


def sentence_bounds(text, start, end):
    """Bounds of the sentence containing text[start:end] in comment-blanked text."""
    stops = [m.end() for m in re.finditer(r"\n[ \t]*\n", text[:start])]
    left = stops[-1] if stops else 0
    for m in STRUCT.finditer(text, left, start):
        if m.end() <= start:
            left = max(left, m.end())
    for i in range(start - 1, left - 1, -1):
        if _is_terminator(text, i):
            left = i + 1
            break
    para = re.search(r"\n[ \t]*\n", text[end:])
    right = end + para.start() if para else len(text)
    m = STRUCT.search(text, end, right)
    if m:
        right = m.start()
    for i in range(end, right):
        if _is_terminator(text, i):
            right = i + 1
            while right < len(text) and text[right] in "'\")}":
                right += 1
            break
    return left, right


def claim_at(blank, start, end):
    """The claim of the cite at blank[start:end] (comment-blanked text): its sentence, whitespace
    runs collapsed."""
    left, right = sentence_bounds(blank, start, end)
    return " ".join(blank[left:right].split())


def make_anchor(text, start, end):
    """Shortest source snippet around text[start:end] that is unique in text: the cite plus a few
    words before it on its line, widened word by word until unique (key lists not counting:
    common.anchor_spans)."""
    line_start = text.rfind("\n", 0, start) + 1
    s = start
    for _ in range(3):
        m = re.search(r"\S+\s*$", text[line_start:s])
        if not m:
            break
        s = line_start + m.start()
    e = end
    while len(common.anchor_spans(text, text[s:e])) > 1:
        m = re.search(r"\S+\s*$", text[:s])
        n = re.match(r"\s*\S+", text[e:])
        if m and (not n or s - m.start() <= len(n.group(0))):
            s = m.start()
        elif n:
            e += n.end()
        else:
            break
    return text[s:e]


def parse_scope(scope, latex_root):
    m = re.match(r"^(.*?):(\d+)-(\d+)$", scope)
    path, lo, hi = (m.group(1), int(m.group(2)), int(m.group(3))) if m else (scope, 1, 10 ** 9)
    full = path if os.path.isabs(path) else os.path.join(latex_root, path)
    rel = os.path.relpath(full, latex_root)
    return full, rel, lo, hi


def collect_file(full, rel, lo=1, hi=10 ** 9):
    with open(full, encoding="utf-8") as f:
        text = f.read()
    blank = blank_comments(text)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    cites, placeholders = [], []
    for m in CITE.finditer(blank):
        line = bisect.bisect_right(starts, m.start())
        if not lo <= line <= hi:
            continue
        keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
        anchor = make_anchor(text, m.start(), m.end())
        claim = claim_at(blank, m.start(), m.end())
        for key in keys:
            if key.lower().startswith("todo"):
                placeholders.append({"file": rel, "line": line, "key": key, "anchor": anchor})
                continue
            cites.append({"id": common.record_id(rel, key, claim), "file": rel, "line": line,
                          "anchor": anchor, "key": key, "claim": claim,
                          "claim_sha256": common.claim_hash(claim)})
    return cites, placeholders


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scope", nargs="+")
    p.add_argument("--out", help="write the JSON here instead of stdout")
    common.add_path_args(p)
    args = p.parse_args(argv)
    paths = common.Paths(args)
    cites, placeholders = [], []
    for scope in args.scope:
        full, rel, lo, hi = parse_scope(scope, paths.latex)
        c, ph = collect_file(full, rel, lo, hi)
        cites += c
        placeholders += ph
    known = common.parse_bib(paths.bib) if os.path.exists(paths.bib) else {}
    unknown = sorted({c["key"] for c in cites if known and c["key"] not in known})
    out = {"citations": cites, "placeholders": placeholders, "unknown_keys": unknown}
    text = json.dumps(out, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        keys = sorted({c["key"] for c in cites})
        print("citations {} (keys {}), placeholders {}, unknown keys {} -> {}".format(
            len(cites), len(keys), len(placeholders), len(unknown), args.out))
    else:
        print(text)


if __name__ == "__main__":
    main()
