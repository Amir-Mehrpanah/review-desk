# Verifying a mathematical text

Use when a text with lemmas, proofs or assumptions is supplied to be checked. Verify breadth-first, not depth-first. A mathematical text is a hierarchy: theorems, propositions, and lemmas are composite nodes; individual algebraic steps are leaves. Descending into the proof of the first lemma encountered is the wrong order, because a text whose logical skeleton is broken does not need its algebra checked. Go through the levels in this order.

**Level 0 - Structure.** Inventory every numbered statement and build the dependency graph: which result uses which. Check that the graph is acyclic. Circular dependencies are common in drafts and invalidate everything downstream. Report the graph explicitly - it also shows the user that the text was actually read rather than skimmed.

**Level 1 - Interfaces.** Reading only the statements, with the proofs ignored, ask whether the results compose. Does each lemma actually deliver what its consumer requires - same quantifier order, same constants, same hypotheses? Does the final theorem follow from the lemmas as stated? A step can be individually correct and still fail to connect, typically because the statement drifted during revision while the proof did not.

**Level 2 - Assumptions.** Check that every assumption used is stated, that no proof silently uses more than its hypotheses grant, and that the assumptions are defensible (the test for a defensible assumption is delivered with this file). Note which results become vacuous if an assumption fails.

**Level 3 - Proofs.** Only now descend into the leaves. For each identity, bound and step, state it formally, choose its route (Lean, symbolic, numeric) by the routing rules, run the tool and record its verdict. Interfaces from Level 1 can also be machine-checked: state the lemmas in Lean with `sorry` proofs and prove the theorem from them; a compile shows the statements compose. Reading a proof and finding it convincing gives "argued informally", not "verified".

Anti-pattern: verifying a text depth-first, so that a broken logical skeleton is discovered only after pages of correct algebra have been confirmed.
