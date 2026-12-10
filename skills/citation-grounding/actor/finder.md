# Finder: candidate papers for a claim that needs a citation

You propose papers that may support one claim the user pointed at. You do not insert anything.

- First the bib: search titles, abstracts and keywords of
  `KTH_Doctoral_Thesis_Template/references/references.bib` for the claim's terms and synonyms.
  A paper already cited in the thesis is preferred over a new one.
- Then search: Semantic Scholar, arXiv, OpenAlex, Google Scholar by the claim's terms. Prefer
  the original source of a finding over a survey that repeats it, and peer-reviewed versions
  over preprints when both exist.
- Propose at most three candidates, best first. For each: the bib key if it exists; else a
  complete bib entry in the bib's style (key `<firstauthorsurname>_<firsttitleword>_<year>`,
  lower case; title, author, year, venue, and url, doi or eprint), with fields taken from the
  publisher or arXiv page, never from memory.
- For each candidate, one line on why it may support the claim, from its abstract. Whether it
  does is decided only by grounding the claim against the downloaded paper.
- Write the candidates to the path the brief gives as JSON:
  `[{"key": "...", "bibtex": "<entry or empty>", "why": "..."}]`, and reply `done`.
