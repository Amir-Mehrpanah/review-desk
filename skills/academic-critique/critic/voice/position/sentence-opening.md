# Voice: the first sentence of a paragraph

Base: papers A, C, D, E; 211 prose paragraphs outside abstracts (what the opener does), of which 173 have two or
more sentences (form of the opener, against 214 middle sentences).

- `V:open-1` The opener is a topic statement, a statement of what we do, or a link back. Counts of 211: topic 53
  (25%), what we do 53 (25%), link back 46 (22%), signpost 22 (10%), prior-work-led 18, definition 16, float-led
  3, question 0. The top three lead in C, D and E; in A, definitions (9 of 43) rank with them. Flag a float-led opener ("As shown in [Fig], ...") or a
  question as the opener of a longer paragraph.
- `V:open-2` No contrast, result or additive connective opens a paragraph, except inside a run of limitations:
  However, Nonetheless, Instead, In contrast 1 of 173; Therefore, Thus, Hence 2 of 173; Moreover, Furthermore,
  Also 1 of 173. Flag one.
- `V:open-3` A fronted reason, purpose or concession is normal here: subject-first openers 98 of 173 (57%) against
  161 of 214 middle sentences (75%); Since, As, Given, Because 22 of 173 (13%); To 9 (5%); While, Although,
  Despite 8 (5%). Do not flag a fronted opener.
- `V:open-4` Relation: the opener may be the paragraph's longest sentence. Mean 22.7 words against 20.1 in the
  middle (the opener is at least as long in every paper: A 24.9, C 23.4, D 21.2, E 21.1); over 30 words in 28 of
  173 (16%) against 11%. Do not flag a long opener for length alone.
- `V:open-5` A link back takes a measured form and names what it links to. Of 46: a numbered result or section as
  anchor ("[Prop] shows ...") 12, "This" or "These" plus a noun 10, a gloss marker ("In this view", "Intuitively")
  9, a participle or "Given" recap ("Having established ...") 6, an explicit recap ("Recall that") 4, other 5.
  Flag a bare "This" with no noun when the antecedent is a whole paragraph.
- `V:open-6` "We" as the first word is no more common here than elsewhere: 22 of 173 (13%) against 25 of 214
  (12%). "We" usually enters after a fronted clause. Do not prescribe "We" as an opener.
