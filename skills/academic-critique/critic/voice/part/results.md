# Voice: experiments and results

Base: papers A, C, D, E; 10 experiment units, 138 sentences, 42 prose paragraphs. n under 25 for units: an
indication.

- `V:res-1` First sentence: a link back to what the experiments test (5 of 10), or what we do (3).
- `V:res-2` Last sentence: a further fact 3, a pointer 2, a forward segue 2, the takeaway 2, future work 1 of 10;
  never a summary.
- `V:res-3` Paragraph openers are long "we" sentences with a reference: what we do 18 of 42 (43%); "we" in 25 of
  42 (60%); a reference in 19 of 42 (45%); over 30 words in 12 of 42 (29%). Do not flag a long opener here.
- `V:res-4` A result paragraph opens on a recap or the claim, not on the figure: float-led openers 2 of 42 here,
  3 of 211 in all prose.
- `V:res-5` Run-in headers are common: 17 of 42 paragraphs. A header may be a short claim in an experiments
  section; elsewhere it is a noun phrase.
- `V:res-6` Cuts keep the balance between theory and experiments; flag a cut that removes a whole experiment
  while theory of the same weight stays.
