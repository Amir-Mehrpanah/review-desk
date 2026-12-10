"""Shared helpers for the citation-grounding scripts (Python 3.10, standard library only).

Layout (record format: ~/review-desk/docs/grounding-format.md):
  <root>/cited_papers/grounding.json      records read by the review desk
  <root>/cited_papers/<key>.pdf           papers
  <root>/cited_papers/text/<key>.txt      pdftotext output, one form feed per page
Citation `file` paths are relative to the LaTeX root (<root>/<latex>).
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import unicodedata

DEFAULT_ROOT = os.path.expanduser("~/kth/thesis")
DEFAULT_LATEX = "KTH_Doctoral_Thesis_Template"
DEFAULT_BIB = "references/references.bib"
VERDICTS = ("grounded", "partial", "ungrounded", "unavailable")
# why a paper is `missing` or `mismatch` (papers[key].reason, set by fetch.py)
REASONS = ("paywalled", "no-open-copy-found", "download-blocked", "not-a-pdf",
           "identity-mismatch", "book", "no-identifier")


def add_path_args(parser):
    parser.add_argument("--root", default=DEFAULT_ROOT, help="project root holding cited_papers/")
    parser.add_argument("--latex", default=DEFAULT_LATEX, help="LaTeX root, relative to --root")
    parser.add_argument("--bib", default=DEFAULT_BIB, help="bib file, relative to the LaTeX root")


class Paths:
    def __init__(self, args):
        self.root = os.path.abspath(os.path.expanduser(args.root))
        self.latex = os.path.join(self.root, args.latex)
        self.bib = os.path.join(self.latex, args.bib)
        self.papers = os.path.join(self.root, "cited_papers")
        self.text_dir = os.path.join(self.papers, "text")
        self.store = os.path.join(self.papers, "grounding.json")

    def pdf(self, key):
        return os.path.join(self.papers, key + ".pdf")

    def text(self, key):
        return os.path.join(self.text_dir, key + ".txt")

    def rel_pdf(self, key):
        return "cited_papers/" + key + ".pdf"

    def tex(self, rel):
        return os.path.join(self.latex, rel)


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# a \cite command; group 1 is its key list
CITE = re.compile(
    r"\\(?:cite|citep|citet|citealp|citealt|parencite|textcite|autocite|footcite)\*?"
    r"\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")


def cite_free(text):
    """text with every \\cite key list emptied, command and [..] options kept:
    \\citep[p.~3]{a,b} -> \\citep[p.~3]{}. A key list never counts when an anchor or a claim
    is compared, nor in a record id or claim hash."""
    return CITE.sub(lambda m: m.group(0)[:m.start(1) - m.start()] + "}", text)


def claim_hash(claim):
    """claim_sha256 of a record: sha256 of the claim with its key lists emptied."""
    return sha256(cite_free(claim))


def record_id(file, key, claim):
    """sha256 of file, key and the claim with its key lists emptied (joined by newlines),
    first 12 hex characters."""
    return sha256("\n".join((file, key, cite_free(claim))))[:12]


def legacy_ids(rec):
    """(id, claim_sha256) as computed before key lists were emptied (claim verbatim)."""
    return (sha256("\n".join((rec["file"], rec["key"], rec["claim"])))[:12],
            sha256(rec["claim"]))


def upgrade_record(rec):
    """Rewrite a record's legacy id and claim_sha256 (both from the claim with key lists) to the
    current ones, in place; True when it changed. Records already current are left alone."""
    try:
        old = legacy_ids(rec)
        new = (record_id(rec["file"], rec["key"], rec["claim"]), claim_hash(rec["claim"]))
    except (KeyError, TypeError):
        return False
    if (rec.get("id"), rec.get("claim_sha256")) != old or old == new:
        return False
    rec["id"], rec["claim_sha256"] = new
    return True


def anchor_spans(text, anchor):
    """(start, end) of every non-overlapping occurrence of anchor in text, where each \\cite in
    the anchor matches the same command and options with any key list; all else verbatim."""
    parts, i = [], 0
    for m in CITE.finditer(anchor):
        parts.append(re.escape(anchor[i:m.start(1)]) + r"[^}]*\}")
        i = m.end()
    parts.append(re.escape(anchor[i:]))
    return [m.span() for m in re.finditer("".join(parts), text)] if anchor else []


# ---------------------------------------------------------------- store

def empty_store():
    return {"version": 1, "papers": {}, "citations": []}


def load_store(path):
    if not os.path.exists(path):
        return empty_store()
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("version", 1)
    data.setdefault("papers", {})
    data.setdefault("citations", [])
    for rec in data["citations"]:  # records written before key lists stopped counting
        upgrade_record(rec)
    return data


def write_json_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


@contextlib.contextmanager
def locked_store(path):
    """Read-modify-write grounding.json under an exclusive lock; written atomically on exit."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(os.path.join(os.path.dirname(path), ".grounding.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_store(path)
        yield data
        write_json_atomic(path, data)


# ---------------------------------------------------------------- bib

def parse_bib(path):
    """-> {key: {field: value}} with braces of the value kept as written (outer pair removed)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    entries = {}
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text):
        if m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        i, depth = m.end(), 1
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        body = text[m.end():i - 1]
        fields = {"ENTRYTYPE": m.group(1).lower()}
        j = 0
        for fm in re.finditer(r"(\w[\w-]*)\s*=\s*", body):
            if fm.start() < j:
                continue
            k = fm.end()
            if k < len(body) and body[k] == "{":
                d, s = 0, k
                while k < len(body):
                    d += {"{": 1, "}": -1}.get(body[k], 0)
                    k += 1
                    if d == 0:
                        break
                value = body[s + 1:k - 1]
            elif k < len(body) and body[k] == '"':
                e = body.find('"', k + 1)
                value, k = body[k + 1:e], e + 1
            else:
                e = re.search(r"[,\n]", body[k:])
                value = body[k:k + (e.start() if e else len(body))].strip()
                k += e.start() if e else len(body)
            fields[fm.group(1).lower()] = value.strip()
            j = k
        entries[m.group(2)] = fields
    return entries


def plain_title(title):
    t = re.sub(r"\\[a-zA-Z]+\*?\s*", "", title or "")  # \mkbibquote, \emph, ...
    return re.sub(r"\s+", " ", re.sub(r"[{}\\]", "", t)).strip()


# ---------------------------------------------------------------- text matching

_FOLD = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "−": "-", "­": "",
}


def fold(ch):
    """One character with quotes and dashes folded and NFKC applied (ligatures split)."""
    return unicodedata.normalize("NFKC", _FOLD.get(ch, ch))


def alnum_key(text):
    """Lower-case letters and digits only: for comparing titles, never quotes."""
    return "".join(c for ch in text for c in fold(ch).lower() if c.isalnum())


def literal_form(text, keep_break_hyphen):
    """Method A normalisation of `text` -> (normalised, offsets into text per character).

    Only: quote/dash folding and NFKC (ligatures), every whitespace run -> one space, soft hyphens
    dropped, and a hyphen at a line end between letters either removed with the line break
    ("meth-\nods" -> "methods") or kept without it ("self-\nsupervised" -> "self-supervised").
    Case, punctuation and every other character are kept: no fuzzy matching.
    """
    out, where = [], []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "-" or ch == "\u2010":
            j = i + 1
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "\n" and out and out[-1].isalpha():
                k = j
                while k < n and text[k].isspace():
                    k += 1
                if k < n and text[k].isalpha():
                    if keep_break_hyphen:
                        out.append("-")
                        where.append(i)
                    i = k
                    continue
        if ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                where.append(i)
            i += 1
            continue
        for c in fold(ch):
            out.append(c)
            where.append(i)
        i += 1
    return "".join(out), where


def find_literal(paper_text, quote):
    """Method A: offsets (start, end) in paper_text of every literal occurrence of the quote,
    under literal_form with the line-end hyphen removed, then kept."""
    q = literal_form(quote, True)[0].strip()
    if not q:
        return []
    hits = set()
    for keep in (False, True):
        s, where = literal_form(paper_text, keep)
        i = s.find(q)
        while i >= 0:
            hits.add((where[i], where[i + len(q) - 1] + 1))
            i = s.find(q, i + 1)
    return sorted(hits)


def word_tokens(text):
    """Method B normalisation, written independently of method A: fold, lower case, drop every
    hyphen (and the line break after one), split into runs of letters and digits."""
    t = "".join(fold(ch) for ch in text).lower()
    t = re.sub(r"-\s*", "", t)
    return re.findall(r"\w+", t)


def contains_words(haystack, needle):
    """True when the token list `needle` occurs contiguously in `haystack`."""
    if not needle:
        return False
    first = needle[0]
    return any(haystack[i:i + len(needle)] == needle
               for i, w in enumerate(haystack) if w == first)


def page_of(paper_text, offset):
    """1-based page of an offset: pdftotext ends each page with a form feed."""
    return paper_text.count("\f", 0, offset) + 1
