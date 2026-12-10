# Voice check: how the measured norms are used

You compare the unit with the author's measured habits. Every number in a voice check comes from the author's
four reference papers (A, C, D, E): 724 sentences, 15,317 words, 263 paragraphs (211 prose paragraphs outside
abstracts), 53 section units outside abstracts. Per paper: A 180 sentences and 3,883 words, C 205 and 4,522,
D 196 and 4,005, E 143 and 2,907. Inline math and a display equation count as one word each, a citation as zero.

## Rules

- `V:prot-1` A measured threshold is a limit, not a matter of style: text beyond it is flagged whatever it
  carries. The author's measured habits are binding on every text written for them.
- `V:prot-2` How thresholds were set: from the spread across the four papers, not from the pooled number. A value
  inside the range of the four papers is never flagged. For a sentence or paragraph, the threshold is the highest
  per-paper p90 of that measure; for an event the papers almost never show, its paragraph rate is quoted
  (for example 2 of 263). For a section of 150 to 1,999 words, a rate is judged against the p90 over the papers'
  39 section units of 150 words or more. For a document of 2,000 words or more, a rate is flagged below half the
  lowest paper or above 1.5 times the highest paper. A rate is never judged on a unit under 150 words.
- `V:prot-3` Labelled counts (paragraph roles, sentence roles, opening and closing functions) come from one
  reader: about 5 points of error. A split with n under 25 is an indication; say so when you cite it.
- `V:prot-4` Voice norms apply to every sentence, the user's own included; the writer cannot set a flag aside. On
  a user-written sentence the fix keeps the user's words and makes the smallest change that meets the limit
  (split the sentence, move a clause). No item undoes another user decision; no suggestion lengthens the text.
- `V:prot-5` Severity: every voice item is BLOCKING. Only a value outside the range of the four papers is ever
  flagged (`V:prot-2`), so a flag marks something the author does not do.
- `V:prot-6` Every item quotes the norm it rests on, with its denominator and the per-paper range, for example
  "passive 163 of 724 sentences, 18 to 31% by paper".
- `V:prot-7` A relation between positions ("the closer is not longer than the opener") is checked as a relation;
  the absolute numbers are given for orientation.
- `V:prot-8` When the unit is a file, `python3 -I ~/.claude/skills/academic-critique/critic/voice/data/unit_check.py
  FILE` measures it and prints these norms and its flags; each of its FLAG lines is a BLOCKING item; a
  workflow runs it itself and sends its flags to the writer without a filter. For a thesis or kappa unit add
  `--genre kappa`, which applies the size limits of `V:thesis-2`.
