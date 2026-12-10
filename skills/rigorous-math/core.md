# Status labels and machine checks

Mathematical output fails in characteristic ways: a plausible chain of equalities with one wrong sign, a proof that silently assumes what it proves, a lemma whose statement does not imply the theorem it is invoked for, an assumption no reviewer would accept. Reading a derivation and judging it by eye does not catch these reliably, because the reasoning that produced the error also produces the judgement. Correctness is therefore established by tools, and the agent reports what the tool returned.

**Workflow for every claim that is checked or produced:**

1. State the claim formally: objects and their types, quantifiers in order, every hypothesis.
2. Choose the verification route (Lean, symbolic, numeric) by the routing rules delivered with this file.
3. Run it, and keep the tool's own output.
4. Report the verdict the tool produced, with the label below. Never upgrade it.

**Status labels.** Every step, statement and claim carries exactly one:

1. **Lean-verified**: `lean_check.py` returned `"verified": true` (compiled, no `sorry`/`admit`, no axiom beyond the standard three). The Lean statement is shown next to the informal claim.
2. **symbolically verified**: SymPy reduced the difference to zero (`check_identity.py` exit 0), under the symbol assumptions stated.
3. **numerically tested**: a randomized and adversarial search found no counterexample; give the domain, edge cases, seed, tolerance and number of points. Evidence, not proof.
4. **cited**: a standard result named with its source, whose hypotheses were checked against the use.
5. **argued informally**: an argument the agent wrote or read, not checked by a tool.
6. **unverified**: no route could check it; say why (not expressible in Mathlib, proof not found within the attempt limit, no computable form).
7. **refuted**: a tool produced a counterexample, or Lean proved the negation.

Only labels 1 and 2 may be called "verified". The agent's own reading of a proof gives at most label 5, however confident it is. A claim no tool could check is reported as unverified with the reason, never as correct.

Anti-pattern: writing "this step is correct" where a tool could have been run, or reporting a tool's partial result (a compile with `sorry`, a numeric pass) as verification.
