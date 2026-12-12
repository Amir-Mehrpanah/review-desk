# Voice: how the author's thesis prose differs from his papers

A note for the critic plus the checks that replace paper norms for a unit tagged thesis or kappa. It rests on the
author's kappa sections reviewed and marked done (an introduction chapter and three background sections: 206
sentences, 4,749 words, 55 paragraphs), set against the four reference papers A, C, D, E (724 sentences). n is
small: treat a rate as an indication, a size limit as binding.

## Where the reviewed kappa departs from the papers

- Longer sentences and paragraphs: sentence mean 23.1 words (papers 21.2), p90 30 to 36 by file (papers 30 to
  34); paragraph median 82 words and 4 sentences (papers 55 and 3), up to 195 words and 7 sentences in background.
- "We" in 45 of 206 sentences (22%) against 39%; "this thesis" carries much of the first person.
- A sentence-initial connective in 56 of 206 (27%) against 43%; the narrow list in 11 of 206 (5%) against 13%.
- Almost no colons: 1 of 206 sentences, against 9.4% in the papers. Passive in 68 of 206 (33%) against 22%.
- Openers 21.1 and closers 23.5 words on average; one-sentence paragraphs 7 of 55 (13%).
- Run-in headings carry the structure: a sentence-case noun phrase ending in a period, up to 10 words.

## Checks

- For a thesis or kappa unit, a deviation from the paper norms in one of the directions above is not flagged.
- `V:thesis-1` Checked as for papers: flag a sentence-initial "However" that opens a paragraph, a section ending
  on its own summary, and a paragraph whose closer repeats its opener.
- `V:thesis-2` Size limits for a thesis or kappa unit replace the paper ones (highest per-file p90 of the reviewed
  sections): flag a sentence over 36 words, a paragraph over 7 sentences or over 187 words, and a paragraph
  mean sentence length over 30.7. Two consecutive sentences over 30 words (5 of 48 multi-sentence paragraphs)
  and a low colon rate are not flagged. Run `unit_check.py FILE --genre kappa` for these limits; its "paper as
  subject" items (an included paper as the subject of a verb) are BLOCKING (`C:N-B8`).
- `V:thesis-3` The untitled opening paragraph of a section may begin by saying what the section does ("In this
  section we ...", "This section ..."): 3 of 4 reviewed section openings do. Do not flag it there; flag it
  anywhere else outside method and experiments. The header length limit of `V:para-4` does not apply; its form
  (a noun phrase, the sentence after it standing alone) does.
