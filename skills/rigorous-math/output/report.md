# Verification report: per node, with evidence

Report the result of a verification per node (each statement, assumption or checked step), with the status label and the tool evidence behind it. A Lean-checked node shows the Lean statement next to the informal one:

```
Lemma 2 - Lean-verified. Informal: "tr(AB) >= 0 for PSD A, B".
  Lean: theorem (hA : A.PosSemidef) (hB : B.PosSemidef) : 0 <= (A * B).trace
  lean_check: verified true, axioms [propext, Classical.choice, Quot.sound],
  Mathlib <commit>. Back-translation by a second agent matches.
Eq. (7) - symbolically verified. check_identity.py exit 0, x real.
Lemma 3 - numerically tested, not proved. check_bound.py, d in [1, 1e3]
  integer, n in [10, 1e6], seed 0, 3500 points, min relative slack 0.03.
  Lean proof not found within 6 attempts; last error attached.
Lemma 4 - defect. The statement quantifies over all x; the proof fixes x
  before choosing epsilon. Theorem 1 requires the uniform version.
Assumption A2 - contrived. Bounded third derivative of the loss fails for
  ReLU networks; used only in step 4 of Lemma 3.
Step (12) - unverified. Concerns the trained network; no route applies.
```

Summarize with: which results are verified and by which tool, which are only tested, which are defective or refuted, which are unverified and why, and what the minimal repair is. Never merge labels into a single "checked".
