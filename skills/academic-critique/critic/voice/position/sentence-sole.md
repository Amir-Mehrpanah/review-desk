# Voice: a one-sentence paragraph

Base: papers A, C, D, E; 38 one-sentence prose paragraphs of 211 outside abstracts (18%; A 7 of 43, C 13 of 72,
D 17 of 64, E 1 of 32). The spread is too wide for a rate threshold.

- `V:sole-1` It is a claim, a transition or a question, not a stray detail. Of 38, it states what we do 13,
  is a signpost or transition 11, links back with a reading of a result 7, states a topic 3, reports prior work 3,
  defines 1. Flag a one-sentence paragraph that carries a detail belonging to a neighbour.
- `V:sole-2` It is a full sentence, not a punch line: mean 26.9 words (n = 38) against 21.2 for all sentences;
  over 30 words in 13 of 38 (34%); 12 words or fewer in 2 of 38; "we" in 25 of 38 (66%); a colon in 8 of 38
  (21%). Flag one of 12 words or fewer unless it is a pure transition.
- `V:sole-3` A question stands in a motivating position, after a lead-in clause and a colon ("A natural question
  arises: can ...?"). There are 4 questions in 724 sentences: 2 are one-sentence paragraphs, 2 close a paragraph;
  4 of 4 follow a colon; 3 in method sections, 1 in an introduction, none in experiments, discussion or related
  work. Flag a question that opens a longer paragraph or stands in those three section types.
