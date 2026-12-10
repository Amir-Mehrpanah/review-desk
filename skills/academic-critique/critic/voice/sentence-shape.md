# Voice: sentence shape

Base: papers A, C, D, E, 724 sentences, 15,317 words. Ranges are per paper, low to high.

- `V:shape-1` Length. Median 20 words (19 to 22), mean 21.2 (20.3 to 22.1), p10 11, p90 32 (30 to 34). Over 30
  words: 94 of 724 (13%; 9 to 15%). Over 40: 17 of 724 (2.3%; 0.7 to 3.9%). Flag a sentence over 34 words
  (the highest per-paper p90).
- `V:shape-2` Rhythm. Two consecutive sentences over 30 words occur in 3 of 177 multi-sentence prose paragraphs;
  two consecutive sentences of 12 words or fewer in 6 of 177. Flag either. Short sentences are common on their
  own (12 words or fewer: 107 of 724, 14 to 15% in every paper). A paragraph's mean sentence length over 27.6
  words (the highest per-paper p90 over paragraphs of 3 or more sentences) is flagged.
- `V:shape-3` Commas. Mean 1.44 per sentence (1.37 to 1.55); p90 is 3 in every paper; 4 or more in 42 of 724
  (4 to 7%). Flag a sentence with 4 or more commas unless they separate list items.
- `V:shape-4` Passive. 163 of 724 sentences (22.5%; D 18%, C and E 21%, A 31%). In a paragraph of 3 or more
  sentences, flag a passive share over 70% (highest per-paper p90). Flag a passive that hides "we" as the agent
  of the author's own action.
- `V:shape-5` "We". In 284 of 724 sentences (39%; D 32% to C 45%); first word in 91 (12.6%; 9 to 20%). Flag
  "it is shown that" or "it can be seen" where "we" fits.
- `V:shape-6` Openers. Subject-first 515 of 724 (71%; 68 to 76%), prepositional phrase 120 (17%), subordinate
  clause 55 (8%), participial 19, infinitive of purpose 15. Flag a paragraph whose body sentences are fronted in
  more than 70% (highest per-paper p90); the first sentence is exempt, a fronted opener is normal there.
- `V:shape-7` Connectives. Any sentence-initial connective, broad sense, 311 of 724 (43%; E 25% to C 51%).
  "This" opens 60 (8.3%; 7 to 11%); no other connective opens more than 18 of 724 (2.5%). The narrow list
  (However, Therefore, Thus, Hence, Moreover, Furthermore, Finally, Nonetheless, Specifically, In contrast, Next,
  In addition) opens 97 (13.4%; E 7% to A 18%). Flag: a narrow-list word opening over half of a paragraph's
  sentences (4 of 107 paragraphs of 3 or more sentences); the same connective twice in a paragraph, except This,
  These, As, To, In this (1 of 173); two or more of Moreover, Furthermore, Additionally, In addition, Also (2 of 173).
- `V:shape-8` Boosters. 2.15 per 1000 words (1.4 to 3.3). "Clearly", "obviously", "dramatically": 0 uses; flag any.
- `V:shape-9` Hedges. 11.75 per 1000 words (10.2 to 14.8): can 6.1, often 1.8, may 1.4, typically 0.5. A sentence
  is hedged in 162 of 724 (22%). Flag a paragraph over 33 hedges per 1000 words (highest per-paper p90), or a
  hedge on the author's own action or definition.
