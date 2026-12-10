# Step verify: the mechanical checks

`python3 $S/verify.py --collected <run>/collected.json --candidates <run>/results
--out <run>/verified.json --fill-unavailable`. A record passes only when every check passes;
exit 1 lists each failed id with its reasons. No check is judgement and none is waived.

1. Schema: a result has exactly `id`, `verdict`, `quote`, `explanation`, all strings, a known
   verdict and a collected id. A stored record has exactly the fields of the format.
2. Quote found twice, independently: (A) literally in `cited_papers/text/<key>.txt`, after
   only folding unicode quotes and dashes, ligatures (NFKC), whitespace runs and hyphenation
   at line ends, case and punctuation kept; (B) as a word sequence in a fresh `pdftotext` of
   the page A reports and the next. Page and character offset are reported.
3. Quote content: at least 8 words; not only in the paper's reference list; not a
   reference-list-like line; not the title or a heading line.
4. Right paper: the PDF passes the identity check (bib title words, an author surname, the
   year +-1 when page 1 shows a year); otherwise only `unavailable` is accepted.
5. Right key: the key is in the bib; the anchor occurs exactly once in the file; the live
   (uncommented) `\cite` at the anchor holds the key.
6. Not stale: id and `claim_sha256` recomputed from the claim, and the sentence at the anchor
   in the current source is still that claim. Key lists of `\cite`s count in neither 5 nor 6.
7. Verdict rules: `ungrounded`/`unavailable` have an empty quote; `unavailable` only without a
   usable paper; explanation of 1 to 3 sentences, at most 600 characters.

`--fill-unavailable` writes each `unavailable` explanation from `papers[key]`: the `reason`,
the sources tried and their outcomes (shortened to fit 600 characters), and how to place the PDF.

For a single quote: `verify.py --quote <key> "<quote>"` runs checks 2 to 4.
`check.py` runs all of them again over the whole `grounding.json` (plus each stored page) and
exits 1 on any failure: run it before a commit that touches the thesis citations.
