# Plan critic: the layout of a section

Checks for a plan: asked of the goal-tree node and its children before anything under it is written, and of the assembled text once it exists. Default tag in brackets. A subsection is a section nested in another.

- `C:S-14` [BLOCKING] Do the paragraph headings follow the paragraph count: none in a subsection of one paragraph, one on every paragraph of a subsection of more than one, and in a section without subsections an untitled opening paragraph followed by headed ones (a paragraph continuing the previous headed topic may go without)? Flag a heading on a lone paragraph, a missing heading in a multi-paragraph subsection, and a paragraph node that records neither a heading nor its absence. (user)
- `C:S-15` [BLOCKING] Does the section open with one untitled paragraph of 2 to 5 sentences, before its first subsection or headed paragraph, saying what the section covers, why it is needed here and, for several parts, what comes where? Flag a heading followed directly by a subsection or a headed paragraph. (user)
- `C:S-16` [TASTE] Is a subsection padded to two paragraphs when its goal needs one, or does a second paragraph carry no second point the goal needs? Flag it for a merge. (user)
- `C:S-17` [BLOCKING] Does the section have a word budget, does every child record its own, and do the children's budgets add up to the section's? Flag a missing budget and a sum that does not match. (user)
