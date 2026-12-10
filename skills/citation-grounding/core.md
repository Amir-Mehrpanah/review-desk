# Citation grounding: what a record is

A citation is grounded in the cited paper itself: a verbatim passage of the paper (the quote)
that supports the sentence carrying the `\cite` (the claim). One record per (cite, key): a
`\cite{a,b}` gives two records, each judged against its own paper.

- Project root: `~/kth/thesis` unless the brief names another. LaTeX root
  `KTH_Doctoral_Thesis_Template/`, bib `references/references.bib` inside it. Record `file`
  paths are relative to the LaTeX root.
- Papers: `cited_papers/<key>.pdf`; their text `cited_papers/text/<key>.txt` (pdftotext, a
  form feed `\f` ends each page). Records: `cited_papers/grounding.json`, read by the review desk.
- Scripts: `S=~/.claude/skills/citation-grounding/scripts`; every command takes `--root`.
- Verdicts: `grounded` (the quote supports the claim as worded), `partial` (it supports part of
  the claim or a weaker form), `ungrounded` (the paper is identified and read, and does not
  support it), `unavailable` (no usable copy: missing, or the PDF is not the cited work).
  Icons in the desk: green shield, yellow warning, red danger (ungrounded and unavailable).
- A record exists only after every mechanical check in the scripts has passed. No agent marks
  a check as passed, edits `grounding.json` by hand, or argues from memory of a paper.
- Placeholder keys (starting `todo` or `TODO`) are not grounded; they are reported as citations
  still to find.
