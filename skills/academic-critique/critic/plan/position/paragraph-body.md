# Critic, plan: the body paragraphs of a section or part

Asked of the body children of a section or part node, and of a body paragraph node. On assembled text, read the
paragraphs' first sentences in order and ask the same questions of what is there.

- `C:BP-1` Does each body paragraph have one function (preliminary, step, evidence, example, elaboration,
  counterpoint) and name the claim of the section it serves? A node with no function, or two, fails.
- `C:BP-2` Does each body node state `builds_on` (what the previous sibling established) and `prepares` (what the next
  sibling needs)? Is each one thing, and does it match the neighbouring nodes' goals?
- `C:BP-3` Is there a body paragraph that prepares nothing and serves no claim? Flag it for cutting or moving.
- `C:BP-4` Does every preliminary paragraph sit directly before the step that uses it, with that need in its goal?
  Is any term, result or setup used before the paragraph that supplies it?
- `C:BP-5` Read only the children's goals (or, on text, the first sentences) in order: do they state the section's
  argument, and does each say how it supports the section's takeaway?
- `C:BP-6` For each pair of neighbours, can the relation be named (support, consequence, contrast, example, sequence,
  concession)? A pair with no nameable relation is an order problem, not a wording problem.
- `C:BP-7` Are there two neighbours with the same function and point? Flag for merging or sharpening.
- `C:BP-8` Is an example of more than a sentence or two left inside another paragraph, or placed away from the
  statement it illustrates?
