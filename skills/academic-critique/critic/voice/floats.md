# Voice: figures, tables and captions in prose

Base: papers A, C, D, E; 72 of 724 sentences point to a figure or table.

- `V:fl-1` The claim comes first; the figure or table is attached after it. Of 72: in parentheses 44, at the end
  of the sentence 15 ("..., as illustrated in [Fig]."), mid-sentence 11, at the start 2. Flag a reference that
  comes before the claim it supports.
- `V:fl-2` A figure or table opens a sentence at most once per results section (2 of 72 overall, "As shown in
  [Fig], ...") and is never the grammatical subject of a claim. Flag a second one in a section.
- `V:fl-3` One parenthesis style per text: "(see [Fig])" 24 times, bare "([Fig])" 17 times, the bare form mostly in
  the newest paper. Flag a text that mixes the two.
- `V:fl-4` Float references are spread over the paragraph (first sentence 20, middle 23, last 24, one-sentence
  paragraphs 5) and sit in method (26) and experiment (29) sections; the introduction has 7, pointing at the
  teaser figure.
- `V:fl-5` A caption leads with its takeaway, set in bold, then the supporting detail. Source: the author's
  earlier style guide (not measured).
- `V:fl-6` No table or figure numbers typed in prose; point by reference. A breach is BLOCKING.
- `V:fl-7` A pure pointer sentence ("The results are shown in [Tab].") is short (mean 12.9 words, n = 19) and may
  be passive; flag one that is the only sentence about a result.
