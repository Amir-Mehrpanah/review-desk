# Voice: the last sentence of a paragraph

Base: papers A, C, D, E; 173 multi-sentence prose paragraphs outside abstracts.

- `V:close-1` The closer adds a move. Of 173: interpretive claim 30 (17%), what we do or where we stand 27 (16%),
  a further plain fact or definition 25 (14%), pointer to a section, figure or table 17, forward segue 15, future
  work 15, consequence 12, caveat 8, lead-in to an equation or list 7, open gap 7, reason 4, question 3, observed
  result 3, summary 0. Flag a summary closer ("In summary", "Overall", a restatement of the opener) outside a
  conclusion.
- `V:close-2` Relation: the closer is not longer than the opener. Mean 20.6 words against 22.7 for openers
  (closer shorter in A, C, D; E 22.5 against 21.1); 12 words or fewer in 29 of 173 (17%) against 23 of 173 openers
  (13%); over 30 words in 19 of 173 (11%) against 28 (16%).
- `V:close-3` Relation: the closer is less hedged than the middle. Hedges 10.1 per 1000 words against 14.6 in
  middle sentences (holds in C, D, E; equal in A). Flag a closer with two or more hedges.
- `V:close-4` The closer does not lean on a citation: one in 23 of 173 closers (13%) against 39 of 173 openers
  (23%) and 47 of 214 middle sentences (22%).
- `V:close-5` A closer may start with a connective and may be the caveat: connective-led 91 of 173 (53%); a
  contrast connective 16 of 173 (9%). Not flagged.
- `V:close-6` A forward announcement ("Next, we", "In the next section") closes 9 of 36 last paragraphs of a
  section (25%) against 6 of 137 other paragraphs (4%). Flag one that closes a paragraph that is not the last of
  its section.
