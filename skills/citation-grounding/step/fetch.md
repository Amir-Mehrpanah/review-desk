# Step fetch: get the cited papers

`python3 $S/fetch.py --collected <run>/collected.json` (or `fetch.py KEY...`).

- For a key without `cited_papers/<key>.pdf` it tries, in order: arXiv (eprint, or an arXiv id
  in url/doi), the url when it is a PDF or a known landing page (OpenReview, PMLR, NeurIPS,
  CVF, ACL Anthology), Semantic Scholar and OpenAlex by DOI, then an exact-title search.
  No API key, a generic User-Agent, never an e-mail address.
- A download is kept only if it starts with `%PDF-`, is 10 kB to 80 MB, and passes the
  identity check: every bib title word (3+ letters) and at least one author surname appear on
  page 1 (or any of the first 5 pages: a book opens with a cover, a half-title, then its title page),
  and the year (+-1) too when page 1 shows any year (none at all passes). A failing download is discarded and the next source tried.
- Status per paper in `grounding.json`: `downloaded`, `manual` (a PDF the user placed that
  passes identity; never replaced), `missing`, `mismatch` (a placed PDF that fails identity;
  never used). Text goes to `cited_papers/text/<key>.txt`.
- Each search writes `papers[key].tried`: every source in order as `{source, detail, outcome}`
  (no arXiv id, an HTTP 403, an HTML page, paywalled, a PDF that is not the cited work).
  A `missing` or `mismatch` paper also gets one `reason`: `paywalled`, `no-open-copy-found`,
  `download-blocked`, `not-a-pdf`, `identity-mismatch`, `book`, `no-identifier`. fetch prints
  the trail of each such key; `check.py` fails a missing paper without `reason` and `tried`.
- `--candidate-bib FILE` (the add step): a key not in the project bib is read from FILE and
  stored with `candidate: true` and `candidate_bib`; once the key is in the bib it is normal.
- `missing` keys are skipped on later runs unless `--retry-missing`, which searches every
  source again and refreshes `tried` and `reason`.
- A note "only N words of text" means a scanned PDF: report it; it needs OCR before grounding.
- Report each `missing` and `mismatch` key with its `reason` and the outcomes in `tried`: the
  user places the PDF by hand as `cited_papers/<key>.pdf` and runs fetch again.
