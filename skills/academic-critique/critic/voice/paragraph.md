# Voice: paragraph size and run-in headers

Base: papers A, C, D, E, 211 prose paragraphs outside abstracts (list items and theorem-like bodies excluded).
Ranges are per paper.

- `V:para-1` Length. Mean 2.8 sentences (D 2.4 to E 4.0), median 3; median 55 words (D 47 to E 75); p90 5
  sentences (4 to 6) and 99 words (D 77 to E 132). Flag a paragraph over 6 sentences or over 132 words (the
  highest per-paper p90). Over 5 sentences: 13 of 211 (D 0 of 64, E 8 of 32).
- `V:para-2` Position in the section. First paragraph of a unit 3.6 sentences (n = 53), body paragraphs 2.6
  (n = 124), last paragraph 2.4 (n = 42). Relation: the opening paragraph is the longest, the last the shortest.
- `V:para-3` One-sentence paragraphs. 38 of 211 (18%; E 1 of 32, A 7 of 43, C 13 of 72, D 17 of 64): the spread
  is too wide for a rate threshold; judge each by its job (a transition, a claim, a question), never a stray detail.
- `V:para-4` Run-in headers ("\paragraph{...}" or a bold lead phrase) on 51 of 211 (24%): introduction 10 of 22,
  related work 10 of 22, experiments 17 of 42, method 13 of 89, background 1 of 9, discussion 0 of 27; by paper
  E 15 of 32, A 15 of 43, D 21 of 64, C 0 of 72. Use them only on parallel blocks; the header is a noun phrase of
  two to four words naming the subject; the sentence after it stands alone without the header. Flag a header on
  a discussion paragraph, or a header that is a full sentence outside an experiments section.
- `V:para-5` Each sentence can be given one role (context, claim, evidence, definition, link, action, limit),
  and no sentence repeats its neighbour's role without new content. Flag a sentence whose content restates the
  one before it.
