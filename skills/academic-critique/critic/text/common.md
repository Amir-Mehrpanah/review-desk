# Text critic: every unit

Checks for written text. Default tag in brackets.

- `C:X-1` [BLOCKING] Can the unit's single point be stated in one sentence, with nothing in it serving a different point? Flag the part with another point. (Gopen-Swan; Mensh-Kording)
- `C:X-2` [TASTE] Does the opening say whose story this is and attach it to what the reader already has, before anything new? Flag new material first. (Gopen-Swan; Schimel)
- `C:X-3` [TASTE] Is the last element the most important new content or the take-away? Flag an ending on a weak or side thought. (Gopen-Swan; Schimel)
- `C:X-4` [TASTE] Does the end resolve what the opening raised and say something the opening could not? Flag an ending that repeats the opening. (Schimel; Mensh-Kording)
- `C:X-6` [BLOCKING] Does each object, concept and quantity keep the one name it was first given, everywhere in the document, and does each name mean one thing? Compare every name in the unit with the names the document (and any project terms list in the brief) already uses. Flag a second name for an already-named object anywhere in the document, and one name used for two things. Connectives may vary; technical terms never. (Mensh-Kording; Knuth)
- `C:X-14` [BLOCKING] Is any phrase that names an object, quantity, property, method or relation absent from the terms list, the document and the cited source, a figurative phrase included? Flag each such coinage, with the listed name it stands for, or as an unnamed object when there is none. A writer never coins a name. (user)
- `C:X-7` [TASTE] Are items of the same kind (reasons, cases, steps, definitions) in the same syntactic form and order? Flag the item that breaks the pattern. (Mensh-Kording; Knuth)
- `C:X-9` [BLOCKING] Between each pair of adjacent elements, is the relation (cause, contrast, example, consequence) stated or unmistakable? Flag a missing or misleading link: a broken hand-over. (Gopen-Swan; Knuth)
- `C:X-11` [BLOCKING] Does any statement raise a question that is left hanging, or answered much later without a promise? Flag it. (Halmos; Lipton)
- `C:D-5` [BLOCKING] Is every term, technique and symbol defined before or at first use, and only once (a reminder after a long gap is allowed)? Flag an undefined or twice-defined term. (Widom; Knuth)
- `C:OS-1` [BLOCKING] Does every sentence have a job in the unit's goal (claim, support, mechanism, consequence, link)? Flag a sentence with no job, and a fact whose presence the goal does not explain. (user)
- `C:OS-2` [TASTE] Is anything explained that the reader of this venue already knows, or that the contribution does not need? Flag tutorial material. (user)
- `C:OS-19` [BLOCKING] Does any sentence restate an earlier sentence, a caption or the previous paragraph, or only announce the next sentence? Does the unit make a point that the point homes place in another node, or that another part of the document already makes, beyond a cross-reference of at most one clause to its home? Flag the repeat, naming the home or the place that already makes the point. (user)
- `C:OS-75` [BLOCKING] Does every stated count (of items, dimensions, approaches) do work: is the number used or compared, does its exactness matter, or does the text list a whole closed set on purpose? Flag a count that does none of these, and a count that implies a completeness the text does not intend or support, such as a selection of options presented as the whole set. Flag ordinal numbering of items that have no real, used sequence (procedure steps, ranks, events in time); such items are referred to by name.
- `C:SRC-1` [TASTE] Is every sentence on its own source line, with breaks only between sentences and a blank line between paragraphs? Flag a line holding more than one sentence, and a sentence broken across lines.
