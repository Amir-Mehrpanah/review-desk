# Voice: punctuation frequency

Base: papers A, C, D, E, 724 sentences, 15,317 words, 263 paragraphs. Colons and semicolons should appear about as
often as in these papers: flag a clear excess or a clear lack, never a single well-placed mark. Source: the user
(frequency should match the papers) and the measured corpus. Colons inside math are not counted.

- `V:punc-1` Colon rate. 68 colons, 4.4 per 1000 words, in 68 of 724 sentences (9.4%); never two in one sentence.
  By paper, per 1000 words and share of sentences: A 3.1 and 12 of 180 (6.7%), C 5.8 and 26 of 205 (12.7%),
  D 6.5 and 26 of 196 (13.3%), E 1.4 and 4 of 143 (2.8%).
- `V:punc-2` Colon kinds. Before math, a display, an enumeration or a list: 38 (2.5 per 1000; papers 1.0 to 3.8;
  38 of 724 sentences, 5.2%). Run-in label at the start of a sentence or list item ("Label: we ..."): 12 (0.8 per
  1000; 0 to 1.3). Mid-sentence, introducing an elaboration of the clause before it: 18 (1.2 per 1000; A 0.3,
  C 1.1, D 2.8, E 0.3; 18 of 724 sentences, 2.5%, papers 0.6 to 5.6%).
- `V:punc-3` Semicolon rate. 10 semicolons, 0.65 per 1000 words, in 8 of 724 sentences (1.1%). By paper: A 0.5
  (2 of 180), C 0.4 (2 of 205), D 1.5 (4 of 196), E 0 (0 of 143). Uses: two short parallel clauses, a list whose
  items carry commas, a plain-words reading appended to a formal statement ("; simply put, ..."). A lack is never
  flagged (one paper has none).
- `V:punc-4` Thresholds for a paragraph. Two or more colons: 2 of 263 paragraphs; two or more mid-sentence colons:
  0 of 263; one semicolon: 8 of 263; two or more: 1 of 263. Flag two colons, or two semicolons, in a paragraph.
- `V:punc-5` Thresholds for a section of 150 to 1,999 words (p90 over the papers' 39 section units): flag colons
  above 10.9 per 1000 words, mid-sentence colons above 4.9, semicolons above 2.5, or a colon in more than 30% of
  sentences. No lack is flagged at this size: the p10 of every rate is 0.
- `V:punc-6` Thresholds for a document of 2,000 words or more (half the lowest paper, 1.5 times the highest):
  colons outside 0.7 to 9.7 per 1000 words; mid-sentence colons outside 0.13 to 4.1; colons before math or a list
  outside 0.5 to 5.6; share of sentences with a colon outside 1.4% to 20%; semicolons above 2.25 per 1000.
  Below the band is a clear lack, above it a clear excess.
- `V:punc-7` Em dashes. 2.0 per 1000 words (A 0, C 2.2, D 5.2, E 0), as paired parenthetical inserts. More than
  one pair in a paragraph: 2 of 263; flag it. In a document, flag above 7.9 per 1000.
- `V:punc-8` Parentheses other than citations and references: 6.9 per 1000 words (5.9 to 8.2). Three or more in
  a sentence: 8 of 724; four or more in a paragraph: 6 of 263. Flag either.
- `V:punc-9` "i.e." 1.2 per 1000 words (0.25 to 1.8), "e.g." 0.85 (0.3 to 1.5). Twice in one paragraph: "i.e."
  1 of 263, "e.g." 3 of 263. Flag a second one in a paragraph.
