# Voice: how a section or subsection opens

Base: papers A, C, D, E; 53 section units outside abstracts (a unit is the text between two headings: 29
top-level sections and 24 subsections).

- `V:sopen-1` A bare "In this section, we ..." is not the first sentence: it is in 4 of 53 (3 in A). A signpost
  sits later in the opening paragraph or inside a content clause: a signpost sentence somewhere in the opening
  paragraph in 12 of 53 (method 8 of 20, experiments 3 of 10, background 1 of 5, others 0 of 18). Outside method
  and experiments, flag it.
- `V:sopen-2` What the first sentence does depends on the section type: introduction a general statement about
  the object (4 of 4); related work prior work (4 of 7); background a definition (5 of 5); method a link back
  (9 of 20); experiments a link back (5 of 10) or what we do (3); conclusion a summary of the work (4 of 4);
  limitations the limit itself (3 of 3).
- `V:sopen-3` A subsection may open by carrying the previous result forward; a top-level section opens on content.
  Link back as first sentence: 11 of 24 subsections, 3 of 29 top-level sections.
- `V:sopen-4` The first sentence or the next names the object of the title: 26 of 36 units where it applies.
- `V:sopen-5` The first sentence is full-length and not a question: mean 22.9 words (n = 53), 12 words or fewer in
  4 of 53, none under 8; 1 question in 53. Flag a first sentence under 12 words or a question.
- `V:sopen-6` The opening paragraph is more than one sentence and motivates or maps the section: 3.6 sentences
  (n = 53) against 2.6 for middle paragraphs; one sentence in 2 of 53; roles motivation 11, roadmap 11, prior work
  8, setup 6, method 5. Flag a one-sentence opening paragraph.
- `V:sopen-7` A heading followed by subsections has a short preamble: 9 of 10 parent sections; 5 of the 9 have 2
  or 3 sentences. Flag a parent heading followed directly by a subsection heading.
- `V:sopen-8` No run-in header on the first paragraph of a method section: 0 of 20.
