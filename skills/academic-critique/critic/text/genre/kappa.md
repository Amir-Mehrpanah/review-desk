# Text critic: a kappa (summary chapter of a compilation thesis)

Checks for written text. Default tag in brackets.

- `C:A-10` [BLOCKING] Is the text comprehensible without reading the included papers? Flag a passage that needs them. (KTH)
- `C:A-11` [BLOCKING] Is any passage of the included papers reproduced verbatim, or any source, the author's own included, unacknowledged? Flag it. (KTH)
- `C:A-15` [TASTE] Is the audience general within the discipline, with results discussed at a high level and the papers cited for technical statements? Flag technical detail that belongs to a paper. (SU)
- `C:A-16` [TASTE] Does background go only as far as the contributions need? Flag background beyond it. (SU)
- `C:A-18` [BLOCKING] Does the text state each contribution at the level of what was found, why it matters, how it answers its research question and how it relates to the other papers, citing the papers for the detail? Flag a theorem statement, proof, assumption list, derivation or experimental set-up reproduced from the papers, background beyond what the reader needs to follow the contributions or written as a tutorial, and a component longer than the word budget its plan records. (KTH; user)
- `C:A-19` [BLOCKING] Count words and sentences: is each paragraph 40 to 190 words in 2 to 7 sentences, each subsection 70 to 330 words, each section 450 to 1,200 words? Flag a unit outside the range. (user)
- `C:A-20` [TASTE] Is each subsection heading a title-case noun phrase of 2 to 9 words, and each paragraph heading a sentence-case noun phrase ending in a period? Flag a heading with a verb, a finding or a full sentence. (user)
- `C:A-21` [BLOCKING] Does a background paragraph open on the item its heading or goal names, give it in general terms with one or two cited instances, and close in one or two sentences on where we stand on it in the included papers, without restating their results? Flag a paragraph that never reaches the papers, one that opens on the papers, and one that retells a result. (user)
- `C:A-22` [BLOCKING] Are included papers referred to as `Paper~\ref{paper:<key>}` (or `Papers~\ref{...} and \ref{...}`), chapters and sections by `\cref`, and is each prior method or claim cited right after its name or claim at its first mention in the paragraph? Flag another form of paper reference (a paper as the subject of a verb is `C:N-B8`) and a cite placed at the end of a sentence for a method named earlier in it. (user)
- `C:A-23` [BLOCKING] Is the register plain: first person plural for the thesis's choices, no theorem, definition or proof environment, no display equation outside a notation section, no symbol used before it is defined? Flag each. (user)
