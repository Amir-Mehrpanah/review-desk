# Text critic: a section read as a whole

Checks for the assembled text of a section or subsection, run once its children are written, by the reviewer of the parent unit. Read the children together against the parent's goal and the briefs it gave them; a child that passed its own checks can still fail here. Default tag in brackets.

- `C:G-16` [BLOCKING] Read the children in order against the parent's goal. Flag every sentence or paragraph that does not serve that goal, every point made in two children (name the one that keeps it), every fact a child used that its brief did not list, every point a child made that its brief excluded, and every child over its budget by more than a tenth. Send each item to the child's writer, naming the child. (user)
- `C:S-14` [BLOCKING] Count the paragraphs of each subsection: is there no `\paragraph{}` heading in a subsection of one paragraph and one on every paragraph of a subsection of more than one; in a section without subsections, is the opening paragraph untitled and each later paragraph headed (a continuation of the previous headed topic excepted)? Flag each departure. (user)
- `C:S-15` [BLOCKING] Does the section open with an untitled paragraph before its first subsection or headed paragraph, saying what the section covers and why? Flag a heading followed directly by another heading. (user)
- `C:S-17` [BLOCKING] Is the section's word count within its budget by a tenth? Flag the excess with the children that carry it. (user)
