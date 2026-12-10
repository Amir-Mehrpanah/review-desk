#!/usr/bin/env python3
"""Download open-access copies of cited papers and extract their text.

usage: fetch.py KEY... | --collected C.json   [--root R] [--latex L] [--bib B] [--retry-missing]

For each bib key without cited_papers/<key>.pdf, tries in order and keeps the first valid PDF:
  1. arXiv: the eprint field, or an arXiv id in url, doi, journal or note;
  2. the url field: a PDF link, a known landing page with a PDF beside it (OpenReview, PMLR,
     NeurIPS proceedings, CVF open access, ACL Anthology), else the url itself;
  3. by DOI (the doi field, or a DOI in the url): Semantic Scholar (open-access PDF, arXiv id)
     and OpenAlex (open-access status and locations);
  4. by exact title: Semantic Scholar, OpenAlex and arXiv search, accepted only when the
     normalised title equals the bib title;
else the paper is marked `missing` (place it by hand as cited_papers/<key>.pdf; it becomes
`manual`). A download is kept only when it starts with %PDF- and is 10 kB to 80 MB.
No API key; a generic User-Agent; no e-mail address is ever sent.
Text goes to cited_papers/text/<key>.txt (pdftotext, a form feed after each page).
Identity: a PDF is kept only when the bib title words and an author surname are on its page 1
(or any of its first 5 pages: a book opens with a cover, a half-title, then its title page)
and the year (+-1) is too whenever page 1 shows any year (a page 1 without a year passes); a download that fails is discarded and the next source tried; an existing PDF
that fails is marked `mismatch` and never used for grounding.
`papers` in grounding.json is updated; a `manual` paper's file is never replaced. Every search
records `tried` (each source in order: {source, detail, outcome}); a `missing` or `mismatch`
paper also gets a `reason`, one of REASONS. --retry-missing searches `missing` keys again and
refreshes their `tried`.
--candidate-bib FILE: keys not in the project bib are looked up in FILE (the add step's new
entries); such a paper is stored with `candidate: true` and `candidate_bib` (FILE, absolute), and
check.py identifies it against FILE. Once its key is in the project bib it is a normal paper.
"""
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402
import common  # noqa: E402

UA = "Mozilla/5.0 (X11; Linux x86_64) citation-fetch/1.0"
MIN_BYTES, MAX_BYTES = 10_000, 80_000_000
ARXIV_ID = re.compile(r"(?:arxiv[.:/ ]*(?:abs/|pdf/|org/abs/|org/pdf/)?|10\.48550/arxiv\.)"
                      r"(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)
DOI_IN_URL = re.compile(r"(?:doi\.org/|/doi/(?:abs/|pdf/|full/)?)(10\.\d{4,9}/[^\s?#]+)", re.I)
REASONS = common.REASONS
BOOK_TYPES = ("book", "online")


class Log:
    """What was tried for one paper, in order, and the flags that classify a failure."""

    def __init__(self):
        self.tried, self.flags = [], set()

    def add(self, source, detail, outcome, *flags):
        self.tried.append({"source": source, "detail": detail, "outcome": outcome})
        self.flags.update(flags)


def http_get(url, timeout=40, limit=MAX_BYTES + 1):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def describe_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP {}".format(e.code)
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "timed out"
    if isinstance(e, urllib.error.URLError):
        return "network error ({})".format(e.reason)
    return type(e).__name__


def get_json(url):
    """-> (data, None) or (None, short error); a 429 is retried twice after a pause."""
    err = None
    for wait in (0, 3, 8):
        time.sleep(wait)
        try:
            return json.loads(http_get(url, timeout=30, limit=5_000_000).decode("utf-8")), None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, "not found"
            err = describe_error(e)
            if e.code != 429:
                return None, err
        except Exception as e:  # network, timeout, bad JSON
            return None, describe_error(e)
    return None, err + " (rate limited)"


def norm_title(t):
    return common.alnum_key(common.plain_title(t))


def arxiv_ids(entry):
    for field in ("eprint", "url", "doi", "journal", "note", "howpublished"):
        v = entry.get(field, "")
        if field == "eprint" and re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?|[a-z\-]+/\d{7}", v.strip()):
            yield v.strip()
        for m in ARXIV_ID.finditer(v):
            yield m.group(1)


def bib_doi(entry):
    if entry.get("doi"):
        return entry["doi"].strip()
    m = DOI_IN_URL.search(entry.get("url", ""))
    return m.group(1) if m else ""


def landing_pdfs(url):
    u = url.strip()
    if re.search(r"\.pdf($|\?)", u, re.I):
        yield u
    m = re.match(r"https?://openreview\.net/(?:forum|pdf)\?id=([\w-]+)", u)
    if m:
        yield "https://openreview.net/pdf?id=" + m.group(1)
    m = re.match(r"(https?://proceedings\.mlr\.press/v\d+/)([\w-]+)\.html", u)
    if m:
        yield "{0}{1}/{1}.pdf".format(m.group(1), m.group(2))
    m = re.match(r"(https?://(?:proceedings|papers)\.(?:neurips|nips)\.cc/paper(?:_files/paper)?/\d+/)hash/(\w+)-Abstract(-\w+)?\.html", u)
    if m:
        yield "{}file/{}-Paper{}.pdf".format(m.group(1), m.group(2), m.group(3) or "")
    m = re.match(r"(https?://openaccess\.thecvf\.com/.+)/html/(.+)\.html", u)
    if m:
        yield "{}/papers/{}.pdf".format(m.group(1), m.group(2))
    m = re.match(r"https?://aclanthology\.org/([\w.-]+?)/?$", u)
    if m:
        yield "https://aclanthology.org/{}.pdf".format(m.group(1))


def openalex_urls(work):
    """-> (pdf urls, open-access status text) of one OpenAlex work."""
    oa = work.get("open_access") or {}
    urls = [loc["pdf_url"] for loc in [work.get("best_oa_location") or {}] + (work.get("locations") or [])
            if loc and loc.get("pdf_url")]
    if oa.get("oa_url") and oa["oa_url"] not in urls:
        urls.append(oa["oa_url"])
    urls = list(dict.fromkeys(urls))
    if oa.get("is_oa") is False and not urls:
        return [], "paywalled: publisher copy only, no open-access location"
    return urls, ("open access ({})".format(oa.get("oa_status")) if oa.get("is_oa") else
                  "no open-access status") + ("" if urls else ", no PDF link")


def s2_urls(hit, label):
    out = []
    aid = (hit.get("externalIds") or {}).get("ArXiv")
    if aid:
        out.append(("https://arxiv.org/pdf/" + aid, label + " (arXiv id)"))
    url = (hit.get("openAccessPdf") or {}).get("url")
    if url:
        out.append((url, label))
    return out


def doi_sources(doi, log):
    q = urllib.parse.quote(doi, safe="/")
    s2, err = get_json("https://api.semanticscholar.org/graph/v1/paper/DOI:{}?fields=openAccessPdf,externalIds".format(q))
    found = s2_urls(s2, "doi: semantic scholar") if s2 else []
    log.add("doi: semantic scholar", doi, err or ("open-access PDF or arXiv id listed" if found
                                                   else "no open-access PDF, no arXiv id"))
    yield from found
    oa, err = get_json("https://api.openalex.org/works/doi:" + q)
    if not oa:
        log.add("doi: openalex", doi, err)
        return
    urls, status = openalex_urls(oa)
    log.add("doi: openalex", doi, status, *(["paywalled"] if status.startswith("paywalled") else []))
    for u in urls:
        yield u, "doi: openalex"


def title_sources(title, log):
    want = norm_title(title)
    plain = common.plain_title(title)
    if len(want) < 12:
        log.add("title", plain, "title too short to search")
        return
    q = urllib.parse.quote(plain)
    s2, err = get_json("https://api.semanticscholar.org/graph/v1/paper/search/match?query={}"
                       "&fields=title,openAccessPdf,externalIds".format(q))
    err = None if err == "not found" else err  # search/match answers 404 when nothing matches
    hit = next((h for h in (s2 or {}).get("data", [])[:1] if norm_title(h.get("title", "")) == want), None)
    found = s2_urls(hit, "title: semantic scholar") if hit else []
    log.add("title: semantic scholar", "exact-title match", err or (
        "no exact title match" if not hit else "match, " + ("PDF or arXiv id listed" if found else
                                                            "no open-access PDF, no arXiv id")),
            *(["title-hit"] if hit else []))
    yield from found
    oa, err = get_json("https://api.openalex.org/works?per-page=5&filter=title.search:" + q)
    works = [w for w in (oa or {}).get("results", []) if norm_title(w.get("title") or "") == want]
    if not works:
        log.add("title: openalex", "exact-title match", err or "no exact title match")
    for w in works[:1]:
        urls, status = openalex_urls(w)
        log.add("title: openalex", "exact-title match", "match, " + status,
                "title-hit", *(["paywalled"] if status.startswith("paywalled") else []))
        for u in urls:
            yield u, "title: openalex"
    try:
        feed = http_get("https://export.arxiv.org/api/query?max_results=5&search_query=ti:%22{}%22".format(
            urllib.parse.quote(plain.replace('"', ""))), limit=2_000_000).decode("utf-8")
        err = None
    except Exception as e:
        feed, err = "", describe_error(e)
    ids = [m.group(1) for m in re.finditer(r"<entry>.*?<id>https?://arxiv\.org/abs/([^<]+?)(?:v\d+)?</id>"
                                           r".*?<title>(.*?)</title>", feed, re.S) if norm_title(m.group(2)) == want]
    log.add("title: arxiv", "exact-title search", err or ("match " + ids[0] if ids else "no exact title match"),
            *(["title-hit"] if ids else []))
    for aid in ids:
        yield "https://arxiv.org/pdf/" + aid, "title: arxiv"


def candidates(entry, log):
    """Yields (url, source) in order; records every source, also those that give no url."""
    ids = list(dict.fromkeys(arxiv_ids(entry)))
    if not ids:
        log.add("arxiv", "eprint, url, doi, journal, note", "no arXiv id in the bib entry")
    for aid in ids:
        yield "https://arxiv.org/pdf/" + aid, "arxiv"
    url = entry.get("url", "").strip()
    if not url:
        log.add("url", "url field", "no url in the bib entry")
    else:
        pdfs = list(landing_pdfs(url))
        for u in pdfs:
            yield u, "url"
        if url not in pdfs:
            yield url, "url page"
    doi = bib_doi(entry)
    if not doi:
        log.add("doi", "doi field, url", "no DOI in the bib entry")
    else:
        yield from doi_sources(doi, log)
    if not (ids or url or doi):
        log.flags.add("no-id")
    if entry.get("title"):
        yield from title_sources(entry["title"], log)
    else:
        log.add("title", "title field", "no title in the bib entry")


def try_download(url, incoming):
    """-> (path of a valid PDF in `incoming` or None, outcome, flag or None)."""
    try:
        data = http_get(url)
    except urllib.error.HTTPError as e:
        return None, describe_error(e), None if e.code in (404, 410) else "blocked"
    except Exception as e:
        return None, describe_error(e), "blocked"
    if not data.startswith(b"%PDF-"):
        head = data[:2000].lower()
        html = b"<html" in head or b"<!doctype html" in head
        return None, "HTML page, not a PDF" if html else "not a PDF", "html"
    if not MIN_BYTES <= len(data) <= MAX_BYTES:
        return None, "PDF of {} bytes, outside 10 kB to 80 MB".format(len(data)), None
    fd, tmp = tempfile.mkstemp(dir=incoming, suffix=".pdf")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return tmp, "PDF", None


def classify(entry, log):
    """The one `reason` of a paper that was not found, from its log."""
    f = log.flags
    for reason, hit in (("book", entry.get("ENTRYTYPE") in BOOK_TYPES), ("identity-mismatch", "mismatch" in f),
                        ("download-blocked", "blocked" in f), ("paywalled", "paywalled" in f),
                        ("download-blocked", "blocked-page" in f), ("not-a-pdf", "html" in f),
                        ("no-identifier", "no-id" in f and "title-hit" not in f)):
        if hit:
            return reason
    return "no-open-copy-found"


def extract_text(pdf, txt):
    os.makedirs(os.path.dirname(txt), exist_ok=True)
    tmp = txt + ".part"
    r = subprocess.run(["pdftotext", "-enc", "UTF-8", pdf, tmp], capture_output=True, timeout=300)
    if r.returncode != 0 or not os.path.exists(tmp):
        return "pdftotext failed: " + r.stderr.decode("utf-8", "replace")[:200]
    os.replace(tmp, txt)
    with open(txt, encoding="utf-8", errors="replace") as f:
        words = len(f.read().split())
    return None if words >= 200 else "only {} words of text (scanned? needs OCR)".format(words)


def search(key, entry, paths, incoming):
    """Every source in order -> (paper record, note)."""
    pdf, txt, log, seen = paths.pdf(key), paths.text(key), Log(), set()
    for url, how in candidates(entry, log):
        if url in seen:
            continue
        seen.add(url)
        if "arxiv.org" in url:
            time.sleep(1)
        got, outcome, flag = try_download(url, incoming)
        if got:
            why = checks.identity(got, entry)
            if why:  # another paper or version: never kept
                os.remove(got)
                got, outcome, flag = None, "PDF is not the cited work ({})".format(why), "mismatch"
        if flag == "blocked" and how == "url page":
            flag = "blocked-page"
        log.add(how, url, "downloaded" if got else outcome, *([flag] if flag else []))
        if got:
            os.chmod(got, 0o644)
            shutil.move(got, pdf)
            note = extract_text(pdf, txt)
            return {"pdf": paths.rel_pdf(key), "source": url, "status": "downloaded",
                    "tried": log.tried}, note or "downloaded via " + how
    reason = classify(entry, log)
    return {"pdf": paths.rel_pdf(key), "source": "", "status": "missing", "reason": reason,
            "tried": log.tried}, "missing: {} (tried {} sources)".format(reason, len(log.tried))


def fetch_one(key, entry, paths, known, retry_missing, incoming):
    """-> (key, paper record or None to leave unchanged, note)."""
    pdf, txt = paths.pdf(key), paths.text(key)
    prev = known.get(key) or {}
    if os.path.exists(pdf):
        why = checks.identity(pdf, entry)
        source = prev.get("source", "") if prev.get("status") in ("downloaded", "mismatch") else ""
        if why and not source:  # placed by the user: never replaced
            return key, {"pdf": paths.rel_pdf(key), "source": "", "status": "mismatch",
                         "reason": "identity-mismatch",
                         "tried": [{"source": "placed by hand", "detail": paths.rel_pdf(key),
                                    "outcome": "PDF is not the cited work ({})".format(why)}]}, \
                "not the cited work ({}); replace the PDF by hand".format(why)
        if not why:
            note = extract_text(pdf, txt) if not os.path.exists(txt) else None
            rec = {"pdf": paths.rel_pdf(key), "source": source, "status": "downloaded" if source else "manual"}
            if source and prev.get("tried"):
                rec["tried"] = prev["tried"]
            return key, rec, note or "present"
        os.remove(pdf)  # an earlier download that is not the cited work: search again
        if os.path.exists(txt):
            os.remove(txt)
        prev, retry_missing = {}, True
    if entry is None:
        return key, {"pdf": paths.rel_pdf(key), "source": "", "status": "missing", "reason": "no-identifier",
                     "tried": [{"source": "bib", "detail": key, "outcome": "key not in the bib"}]}, "not in the bib"
    if prev.get("status") == "missing" and not retry_missing:
        return key, None, "missing (skipped; --retry-missing to try again)"
    return (key,) + search(key, entry, paths, incoming)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("keys", nargs="*")
    p.add_argument("--collected", help="collect.py output; its citation keys are fetched")
    p.add_argument("--retry-missing", action="store_true")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--candidate-bib", help="bib of candidate entries (keys not in the project bib)")
    common.add_path_args(p)
    args = p.parse_args(argv)
    if not shutil.which("pdftotext"):
        sys.exit("pdftotext is needed (Debian/Ubuntu: apt install poppler-utils)")
    paths = common.Paths(args)
    keys = list(args.keys)
    if args.collected:
        with open(args.collected, encoding="utf-8") as f:
            keys += [c["key"] for c in json.load(f)["citations"]]
    keys = list(dict.fromkeys(keys))
    bib = common.parse_bib(paths.bib)
    cand_bib = os.path.abspath(os.path.expanduser(args.candidate_bib)) if args.candidate_bib else None
    cand = common.parse_bib(cand_bib) if cand_bib else {}
    is_cand = {k for k in keys if k not in bib and k in cand}
    unknown = [k for k in args.keys if k not in bib and k not in cand]
    if unknown:  # a key typed on the command line must exist: a typo is refused, never stored
        sys.exit("fetch.py: not in the bib{}: {}".format(" or the candidate bib" if cand_bib else "", " ".join(unknown)))
    os.makedirs(paths.text_dir, exist_ok=True)
    incoming = tempfile.mkdtemp(prefix=".incoming-", dir=paths.papers)  # per run: runs may overlap
    known = common.load_store(paths.store)["papers"]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [ex.submit(fetch_one, k, bib.get(k) or cand.get(k), paths, known, args.retry_missing, incoming) for k in keys]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    shutil.rmtree(incoming, ignore_errors=True)
    with common.locked_store(paths.store) as store:
        for key, rec, _ in results:
            if rec is None:
                rec = store["papers"].get(key)
                if rec is not None and key in is_cand:
                    rec.update(candidate=True, candidate_bib=cand_bib)
                continue
            if key in is_cand:
                rec.update(candidate=True, candidate_bib=cand_bib)
            if rec["status"] == "missing" and os.path.exists(paths.pdf(key)) and \
                    store["papers"].get(key, {}).get("status") in ("manual", "downloaded"):
                continue  # placed or fetched by a concurrent run meanwhile: keep that
            store["papers"][key] = rec
        papers = store["papers"]
    for key, _, note in sorted(results):
        print("{:45s} {:10s} {}".format(key, papers.get(key, {}).get("status", "?"), note))
    for key in sorted(k for k in keys if papers.get(k, {}).get("status") in ("missing", "mismatch")):
        for t in papers[key].get("tried", []):
            print("  {:43s} {}: {} -> {}".format(key, t["source"], t["detail"], t["outcome"]))
    counts = {}
    for key in keys:
        s = papers.get(key, {}).get("status", "?")
        counts[s] = counts.get(s, 0) + 1
    print("summary:", json.dumps(counts))


if __name__ == "__main__":
    main()
