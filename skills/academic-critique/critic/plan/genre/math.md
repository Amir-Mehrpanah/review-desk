# Plan critic: formal statements and proofs

Checks for a plan: asked of the goal-tree node and its children before anything under it is written, and of the assembled text once it exists. Default tag in brackets.

- `C:S-8` [BLOCKING] Is each theorem preceded by comment, definitions and motivation, stated before its proof begins? Flag a proof that starts before the statement. (Halmos; Steinhardt)
- `C:M-9` [TASTE] Are trivial and degenerate cases (zero, empty, dimension one) addressed where a statement is first made? Flag an unaddressed case. (Halmos)
- `C:M-13` [TASTE] Does each labelled result have the rank its role deserves (theorem for the few main points, then proposition, lemma, corollary), and is each in-text argument with a non-trivial conclusion a stated result? Flag a mis-ranked or unstated result. (Steinhardt)
- `C:M-14` [TASTE] Do two proofs that share steps get a lemma, and is no proof referred to from inside another or done by needless contradiction? Flag it. (Halmos; Knuth)
- `C:M-15` [BLOCKING] Does each formal statement say which claim of the text it supports, with no formalism used only to signal depth? Flag an unattached statement. (Lipton-Steinhardt)
