# Writing the Lean statement so it says what the claim says

Lean proves the formal statement and nothing else. The remaining risk is that the statement differs from the paper's claim, so the statement is written and audited with more care than the proof.

1. **Hypotheses explicit, none extra.** Every hypothesis of the claim is a named argument (`(hA : A.PosSemidef)`, `(hn : 0 < n)`, `[IsProbabilityMeasure P]`). Add no hypothesis the claim does not grant; if one is needed for the proof, the result is a different claim and is reported as such.
2. **Quantifiers in the claim's order.** `∀ ε > 0, ∃ N, ∀ n ≥ N` is not `∃ N, ∀ ε > 0, ...`; write the order the paper means.
3. **Types match the mathematics.** Real quantities live in `ℝ`, not `ℕ`. Lean totalizes partial operations: `x / 0 = 0`, `Real.sqrt` of a negative is `0`, `Real.log 0 = 0`, `Real.log (-x) = Real.log x`, natural subtraction truncates at `0`. A statement that silently relies on these conventions can be true in Lean and false on paper; add the side condition the paper intends (`0 < x`) and check the statement does not become trivially true at those points.
4. **Use Mathlib's definitions** (`Matrix.trace`, `Matrix.PosSemidef`, `Matrix.IsHermitian.eigenvalues`, `deriv`, `HasDerivAt`, `fderiv`, `gaussianReal`, `MeasureTheory.integral`, `Asymptotics.IsLittleO`, `iIndepFun`) rather than home-made ones; a local `def` must be shown in full in the report.
5. **No `axiom`, no `sorry` in the statement's dependencies, no `opaque` stand-ins** for the objects of the claim. `lean_check.py` rejects them.
6. **Guard against vacuity.** A statement whose hypotheses are contradictory is proved by anything. For each nontrivial set of hypotheses, exhibit an instance (an `example` with concrete values, or a numeric sample) showing they can hold together.
7. **Integrals and expectations**: Mathlib's Bochner integral is `0` for a non-integrable function. Include integrability hypotheses the paper assumes, or the equation may hold vacuously.

**Faithfulness check, every time.** The report shows the Lean statement next to the informal claim, with a one-line correspondence for each hypothesis and for the conclusion. Then a second agent that is given only the Lean statement (no paper, no informal claim) writes it out in plain mathematical English; the orchestrator compares that back-translation with the paper's claim and records any difference in scope, quantifiers, constants or hypotheses. Until that comparison is done, the result is "Lean-verified statement, faithfulness unchecked".

Anti-pattern: weakening or specializing the statement until the proof goes through, then reporting the original claim as Lean-verified.
