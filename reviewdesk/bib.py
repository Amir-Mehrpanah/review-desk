"""The bibliography the PDF was built with, for the citation hover card.

`read(bbl, main)` parses the build's .bbl (or, without one, the main file's
thebibliography) into {key: {"title", "authors", "year",
"venue", "doi", "url", "text"}}:
- biblatex (biber): each \\entry{key}{type}...\\endentry, with its \\field{...},
  \\name{author} lists and \\verb fields;
- thebibliography (bibtex): each \\bibitem{key}, its formatted text in "text".
Values are plain text: TeX markup is stripped (`plain`). Keys the build did not
cite are not in the .bbl, so they are not here either.
"""
import re

ENTRY = re.compile(r"\\entry\{([^}]*)\}\{([^}]*)\}(.*?)\\endentry", re.S)
BIBITEM = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}(.*?)(?=\\bibitem|\\end\{thebibliography\})", re.S)
VERB = re.compile(r"\\verb\{(\w+)\}\s*\n\s*\\verb (.*?)\n\s*\\endverb", re.S)
VENUES = ("journaltitle", "booktitle", "eventtitle", "publisher", "institution", "eprinttype")


def _group(text, start):
    """The text of the brace group opening at text[start] == '{', and the index after it."""
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
        i += 1
    return text[start + 1:], len(text)


def plain(tex):
    """TeX markup -> plain text (accents and common macros kept as their letters)."""
    s = tex.replace("\\bibrangedash", "–").replace("\\bibinitperiod", ".").replace("\\bibinitdelim", " ")
    s = s.replace("\\&", "&").replace("--", "–").replace("\\newblock", " ")
    s = re.sub(r"\\bibnamedelim[a-z]*|\\bibdatedash", " ", s)
    s = re.sub(r"\\[`'^\"~=.]\s*\{?([A-Za-z])\}?", r"\1", s)        # \'{e} -> e
    s = re.sub(r"\\[uvHcdbtk](?:\s+|\{)([A-Za-z])\}?", r"\1", s)     # \v{c} -> c (not \bibitem)
    s = re.sub(r"(?<!\\)~", " ", s)
    s = re.sub(r"\\(?:emph|textit|textbf|textsc|mkbibquote|mkbibemph|url|doi|href\{[^}]*\})\s*", "", s)
    s = re.sub(r"\\[A-Za-z@]+\*?", "", s)
    s = s.replace("{", "").replace("}", "")
    return " ".join(s.split())


def _fields(body):
    out = {}
    for m in re.finditer(r"\\field\{(\w+)\}\{", body):
        out[m.group(1)] = plain(_group(body, m.end() - 1)[0])
    for m in VERB.finditer(body):
        out[m.group(1)] = m.group(2).strip()
    return out


def _names(body, role="author"):
    m = re.search(r"\\name\{" + role + r"\}\{\d+\}\{[^}]*\}\{", body)
    if not m:
        return []
    block, _ = _group(body, m.end() - 1)
    names = []
    for person in re.finditer(r"family=\{", block):
        rest = block[person.start():]
        family = plain(_group(rest, rest.index("{"))[0])
        given = re.search(r"given=\{", rest[:rest.find("}}}") if "}}}" in rest else len(rest)])
        first = plain(_group(rest, given.end() - 1)[0]) if given else ""
        names.append((first + " " + family).strip())
    return names


def read(*paths):
    """The entries of the first files that have any (the .bbl, then the main file
    for an inline thebibliography)."""
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                out = parse(handle.read())
        except OSError:
            continue
        if out:
            return out
    return {}


def parse(text):
    out = {}
    for m in ENTRY.finditer(text):
        key, kind, body = m.group(1), m.group(2), m.group(3)
        if key in out:
            continue
        f = _fields(body)
        authors = _names(body) or _names(body, "editor")
        out[key] = {"type": kind, "title": f.get("title", ""), "authors": authors,
                    "year": f.get("year", "") or f.get("date", "")[:4],
                    "venue": next((f[v] for v in VENUES if f.get(v)), ""),
                    "doi": f.get("doi", ""), "url": f.get("url", "") or f.get("eprint", "")}
    for m in BIBITEM.finditer(text):
        out.setdefault(m.group(1), {"text": plain(m.group(2))})
    return out
