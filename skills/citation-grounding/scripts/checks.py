"""Every mechanical check of a grounding record, shared by verify.py (agent candidates) and
check.py (the whole grounding.json). Each check returns reasons; an empty list is a pass.

  schema    the agent result has exactly {id, verdict, quote, explanation}, all strings, a known
            verdict; a stored record has every field of the format with the right type
  key       the key is in the bib; the anchor occurs exactly once in the file; the \\cite at the
            anchor holds the key. A \\cite's key list never counts: in the anchor each \\cite
            matches the same command with any key list (common.anchor_spans)
  stale     id and claim_sha256 recomputed from the claim with key lists emptied; the sentence at
            the anchor in the current source still has that claim, key lists aside
  paper     grounded/partial/ungrounded need a PDF that passes the identity check (bib title words,
            an author surname and the year +-1 on one of the first 5 pages) and its text file; unavailable is
            allowed only when there is no such PDF
  quote     grounded/partial: at least 8 words; found literally in the text file (method A) and,
            independently, as a word sequence in a fresh pdftotext of the reported page and the
            next (method B); not in the paper's bibliography; not reference-list-like; not a title
            or heading line. ungrounded/unavailable: empty quote
  explain   1 to 3 sentences, at most 600 characters
"""
import functools
import itertools
import os
import re
import subprocess
import unicodedata

import collect
import common

MIN_WORDS = 8
MAX_EXPLANATION = 600
AGENT_FIELDS = {"id", "verdict", "quote", "explanation"}
RECORD_FIELDS = {"id": str, "file": str, "line": int, "anchor": str, "key": str, "claim": str,
                 "claim_sha256": str, "verdict": str, "quote": str, "page": (int, type(None)),
                 "explanation": str, "checked": str}
# the user's acceptance (accept.py): together or not at all
ACCEPT_FIELDS = {"accepted": dict, "assessed": str}
BIB_HEAD = re.compile(r"^\s*(?:\d+\.?\s*|[IVX]+\.?\s*)?(?:References|REFERENCES|Bibliography|"
                      r"BIBLIOGRAPHY|Literature Cited|LITERATURE CITED|Works Cited)\s*$", re.M)
AFTER_BIB = re.compile(r"^\s*(?:Appendix|APPENDIX|Appendices|APPENDICES|Supplementary|SUPPLEMENTARY|"
                       r"[A-H](?:\.\d+)?\s+[A-Z][a-z]+(?:\s+[A-Za-z-]+){0,8})\s*$", re.M)
REF_MARKERS = [r"\bet al\.,", r"\bIn Proceedings\b|\bProc\.", r"\barXiv preprint\b|\barXiv:\d",
               r"\b(?:19|20)\d\d[a-z]?\.", r"\bvol\.|\bpp\.|\bpages \d", r"\bdoi\b|https?://"]


# ---------------------------------------------------------------- PDF helpers

def pdf_pages(pdf, first, last):
    """Fresh pdftotext of pages first..last (independent of the stored text file)."""
    r = subprocess.run(["pdftotext", "-enc", "UTF-8", "-f", str(first), "-l", str(last), pdf, "-"],
                       capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def _plain(word):
    return "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))


def _words(text):
    """Accent-stripped lower-case words, with and without joining line-end hyphenation."""
    t = _plain("".join(common.fold(ch) for ch in text)).lower()
    joined = re.sub(r"-\s*\n\s*", "", t)
    # letters and digits split too, so "Caron1,2" (affiliation marks) gives "caron"
    return {w for s in (t, joined) for pat in (r"[a-z0-9]+", r"[a-z]+|[0-9]+") for w in re.findall(pat, s)}


def surnames(author_field):
    out = []
    for a in re.split(r"\s+and\s+", author_field or ""):
        a = re.sub(r"\\[a-zA-Z]+\s*|\\.|[{}]", "", a).strip()
        if not a or a.lower() == "others":
            continue
        last = a.split(",")[0] if "," in a else a.split()[-1]
        out += re.findall(r"[a-z0-9]+", _plain(last).lower())
    return out


TITLE_PAGES = 5   # identity looks at the first pages: a book opens with a cover, a half-title, the title page


def _page_reasons(page1, title, author, year):
    reasons = []
    want = [w for w in re.findall(r"[a-z0-9]+", _plain(common.plain_title(title)).lower()) if len(w) >= 3]
    missing = [w for w in want if w not in page1]
    if not want or missing:
        reasons.append("title words not on page 1: " + " ".join(missing or ["(no title)"]))
    names = surnames(author)
    if not names or not any(n in page1 for n in names):
        reasons.append("no author surname on page 1")
    # the year only contradicts: many workshop papers and renderings print none on page 1,
    # so a page 1 without any year passes on title and author alone
    seen = sorted(w for w in page1 if re.fullmatch(r"(?:19|20)\d\d", w))
    if seen and not (re.fullmatch(r"\d{4}", year or "") and any(str(int(year) + d) in page1 for d in (-1, 0, 1))):
        reasons.append("year {} (+-1) not on page 1 (years there: {})".format(year or "?", " ".join(seen)))
    return reasons


@functools.lru_cache(maxsize=None)
def _identity_cached(pdf, mtime, title, author, year):
    """"page 1" is the first page with text, or a later one of the first TITLE_PAGES that
    passes (a book's title page after its cover and half-title); the reasons are page 1's."""
    first = None
    for n in range(1, TITLE_PAGES + 1):
        words = _words(pdf_pages(pdf, n, n))
        if not words:
            continue
        reasons = _page_reasons(words, title, author, year)
        if not reasons:
            return None
        first = first or reasons
    if first is None:
        return "none of the first {} pages has text".format(TITLE_PAGES)
    return "; ".join(first)


def identity(pdf, entry):
    """Reason the PDF is not the cited work, or None when it is."""
    if not os.path.exists(pdf):
        return "no PDF"
    if entry is None:
        return "key not in the bib"
    return _identity_cached(pdf, os.path.getmtime(pdf), entry.get("title", ""),
                            entry.get("author", ""), entry.get("year", "")[:4])


def paper_entry(key, paper, bib):
    """The bib entry a stored paper is identified against: the project bib's, else, for a
    candidate (fetch.py --candidate-bib), its candidate bib's -> (entry or None, reason or None)."""
    if key in bib:
        return bib[key], None
    if not (paper or {}).get("candidate"):
        return None, None
    path = paper.get("candidate_bib") or ""
    if not os.path.exists(path):
        return None, "candidate bib {} not found".format(path or "(none)")
    entry = common.parse_bib(path).get(key)
    return entry, None if entry else "key not in its candidate bib " + path


# ---------------------------------------------------------------- quote checks

# a line of a reference entry: a [n] or "n." label, "Surname, I.", "Surname I I and", two
# "First Last," names, a year followed by punctuation, "volume n", or a
# REF_MARKERS marker ("et al.," alone is not one: author-year body text is full of it)
REF_LINE = re.compile("|".join([r"^\s*\[\d+\]", r"^\s*\d{1,3}\.(?:\s*$|\s+[A-Z][\w'-]+,)",
                                r"\b[A-Z][a-z'-]+,\s+(?:[A-Z]\.\s*)+", r"^[A-Z][a-z'-]+ [A-Z]{1,3}(?: and|,| \d{4})",
                                r"(?:\b[A-Z][\w'-]+ [A-Z][\w'-]+, (?:and )?){2}",
                                r"\(?\b(?:19|20)\d\d[a-z]?[).,;:]", r"\bvolume \d"] + REF_MARKERS[1:]))
TEXT_LINE = re.compile(r"[^\n\f]*\S[^\n\f]*")
BLANK = re.compile(r"\n[ \t]*\n|\f")
REF_WINDOW = 10      # non-empty lines judged together
REF_SHARE = 0.3      # a window is a reference list when at least this share of its lines are entry lines
REF_LOOKAHEAD = 8    # windows of other text (the other column of a two-column page) before the list starts
REF_GAP = 2          # windows of other text that end the list


def bib_regions(paper):
    """(start, end) spans of reference lists. After a BIB_HEAD heading the non-empty lines are judged
    in windows of REF_WINDOW: a window is part of the list when REF_SHARE of its lines are REF_LINE
    lines. The region starts at the heading (or, after up to REF_LOOKAHEAD windows of other text,
    at the first entry line of the first list window), ends after REF_GAP windows of other text at
    the end of the last entry line and its continuation up to a blank line, and never passes an
    AFTER_BIB heading. A heading with no list window in reach (a table of contents entry, a
    running head) starts no region."""
    regions = []
    for m in BIB_HEAD.finditer(paper):
        stop = AFTER_BIB.search(paper, m.end())
        stop = stop.start() if stop else len(paper)
        lines = TEXT_LINE.finditer(paper, m.end(), stop)
        start, last, misses = None, None, 0
        while misses < (REF_GAP if start is not None else REF_LOOKAHEAD):
            window = [(x.start(), x.end(), bool(REF_LINE.search(x.group())))
                      for x in itertools.islice(lines, REF_WINDOW)]
            if not window:
                break
            if sum(r for _, _, r in window) < REF_SHARE * len(window):
                misses += 1
                continue
            if start is None:
                start = m.start() if not misses else min(s for s, _, r in window if r)
            misses, last = 0, max(e for _, e, r in window if r)
        if start is not None:
            blank = BLANK.search(paper, last, stop)
            regions.append((start, blank.start() if blank else stop))
    return regions


def check_quote(paths, key, quote, title=""):
    """-> (page, offset, reasons) for a grounded/partial quote."""
    if len(quote.split()) < MIN_WORDS:
        return None, None, ["quote has fewer than {} words".format(MIN_WORDS)]
    tpath = paths.text(key)
    if not os.path.exists(tpath):
        return None, None, ["no text file for " + key]
    with open(tpath, encoding="utf-8", errors="replace") as f:
        paper = f.read()
    hits = common.find_literal(paper, quote)
    if not hits:
        return None, None, ["quote not found literally in cited_papers/text/{}.txt (method A)".format(key)]
    regions = bib_regions(paper)
    body = [h for h in hits if not any(a <= h[0] < b for a, b in regions)]
    if not body:
        return None, None, ["quote occurs only in the paper's bibliography"]
    start, end = body[0]
    page = common.page_of(paper, start)
    reasons = []
    if sum(bool(re.search(p, quote)) for p in REF_MARKERS) >= 2:
        reasons.append("quote looks like a reference-list entry")
    line_start = paper.rfind("\n", 0, start) + 1
    line_end = min(i for i in (paper.find("\n", end), paper.find("\f", end), len(paper)) if i >= 0)
    line = paper[line_start:line_end].strip()
    following = paper[line_end:].lstrip(" \t")[1:].lstrip(" \t")[:1]  # first char of the next line
    heading = (line and common.alnum_key(line) == common.alnum_key(quote) and len(line.split()) < 15
               and not re.search(r"[.,:;?!)\]-]$", line) and (not following or not following.islower()))
    if common.alnum_key(quote) == common.alnum_key(title) or heading:
        reasons.append("quote is a title or heading line, not a statement")
    fresh = common.word_tokens(pdf_pages(paths.pdf(key), page, page + 1))
    if not common.contains_words(fresh, common.word_tokens(quote)):
        reasons.append("quote not found on page {} of the PDF by a fresh extraction (method B)".format(page))
    return page, start, reasons


def check_explanation(text):
    n = len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])
    return [] if 1 <= n <= 3 and len(text) <= MAX_EXPLANATION else \
        ["explanation must be 1 to 3 sentences and at most 600 characters"]


# ---------------------------------------------------------------- record checks

def check_agent_schema(cand):
    if not isinstance(cand, dict):
        return ["result is not an object"]
    reasons = []
    if set(cand) != AGENT_FIELDS:
        reasons.append("result fields must be exactly id, verdict, quote, explanation")
    if not all(isinstance(cand.get(k), str) for k in AGENT_FIELDS):
        reasons.append("every result field must be a string")
    if cand.get("verdict") not in common.VERDICTS:
        reasons.append("verdict must be one of " + ", ".join(common.VERDICTS))
    return reasons


def check_paper_trail(paper):
    """A `missing` or `mismatch` paper says why (`reason`) and what fetch tried (`tried`)."""
    reasons = []
    if paper.get("reason") not in common.REASONS:
        reasons.append("reason must be one of " + ", ".join(common.REASONS) + "; run fetch.py --retry-missing")
    tried = paper.get("tried")
    if not isinstance(tried, list) or not tried or not all(
            isinstance(t, dict) and set(t) == {"source", "detail", "outcome"} and
            all(isinstance(v, str) for v in t.values()) for t in tried):
        reasons.append("tried must be a non-empty list of {source, detail, outcome}; run fetch.py --retry-missing")
    return reasons


def check_record_schema(rec):
    base = set(rec) - set(ACCEPT_FIELDS)
    reasons = [] if base == set(RECORD_FIELDS) else \
        ["record fields differ from the format: " + " ".join(sorted(base ^ set(RECORD_FIELDS)))]
    extra = set(rec) & set(ACCEPT_FIELDS)
    if extra:
        acc = rec.get("accepted")
        if extra != set(ACCEPT_FIELDS):
            reasons.append("accepted and assessed come together (accept.py)")
        elif not (isinstance(acc, dict) and acc.get("by") and re.fullmatch(r"\d{4}-\d\d-\d\d", str(acc.get("date", "")))):
            reasons.append("accepted must say by whom and when (accept.py)")
        elif rec.get("verdict") != "grounded" or rec.get("assessed") not in common.VERDICTS or not rec.get("quote"):
            reasons.append("an accepted record is grounded, keeps the checked verdict in assessed and its quote")
    for k, t in RECORD_FIELDS.items():
        if k in rec and not isinstance(rec[k], t):
            reasons.append("field {} has the wrong type".format(k))
    if rec.get("verdict") not in common.VERDICTS:
        reasons.append("verdict must be one of " + ", ".join(common.VERDICTS))
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", str(rec.get("checked", ""))):
        reasons.append("checked must be a date YYYY-MM-DD")
    return reasons


class Context:
    """Caches the bib, source files and their current citations for one run."""

    def __init__(self, paths):
        self.paths = paths
        self.bib = common.parse_bib(paths.bib)
        self._files = {}

    def source(self, rel):
        if rel not in self._files:
            full = self.paths.tex(rel)
            if os.path.exists(full):
                with open(full, encoding="utf-8") as f:
                    text = f.read()
                self._files[rel] = (text, collect.collect_file(full, rel)[0])
            else:
                self._files[rel] = (None, [])
        return self._files[rel]


def check_citation(ctx, rec):
    """Key, stale, paper, quote and explanation checks of one record (stored or candidate).
    -> (page, offset, reasons)."""
    reasons = []
    key, verdict, quote = rec["key"], rec["verdict"], rec["quote"]
    if key not in ctx.bib:
        reasons.append("key {} is not in the bib".format(key))
    text, _ = ctx.source(rec["file"])
    if text is None:
        return None, None, reasons + ["source file {} not found".format(rec["file"])]
    spans = common.anchor_spans(text, rec["anchor"])  # key lists do not count
    if len(spans) != 1:
        reasons.append("anchor occurs {} times in {}, must be once".format(len(spans), rec["file"]))
    if common.record_id(rec["file"], key, rec["claim"]) != rec["id"] or \
            common.claim_hash(rec["claim"]) != rec["claim_sha256"]:
        reasons.append("id or claim_sha256 does not match the claim")
    if len(spans) == 1:
        pos, end = spans[0]
        blank = collect.blank_comments(text)  # comments removed
        held = [m for m in collect.CITE.finditer(blank, pos, end)
                if key in {k.strip() for k in m.group(1).split(",")}]
        if not held:
            reasons.append("the \\cite at the anchor does not hold key " + key)
        elif common.record_id(rec["file"], key, collect.claim_at(blank, *held[0].span())) != rec["id"]:
            reasons.append("stale: the sentence at the anchor no longer is the claim; collect again")
    why_not = identity(ctx.paths.pdf(key), ctx.bib.get(key))
    has_text = os.path.exists(ctx.paths.text(key))
    page = offset = None
    if verdict in ("grounded", "partial", "ungrounded"):
        if why_not:
            reasons.append("paper not usable ({}): verdict can only be unavailable".format(why_not))
        elif not has_text:
            reasons.append("no text file: run fetch.py")
    if verdict in ("grounded", "partial") and not why_not and has_text:
        page, offset, why = check_quote(ctx.paths, key, quote, ctx.bib.get(key, {}).get("title", ""))
        reasons += why
    if verdict in ("ungrounded", "unavailable") and quote:
        reasons.append("quote must be empty for " + verdict)
    if verdict == "unavailable" and not why_not:
        reasons.append("the paper is available and identified: judge it, do not mark unavailable")
    reasons += check_explanation(rec["explanation"])
    return page, offset, reasons
