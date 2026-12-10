# When a Lean proof attempt fails: bounded attempts, then fall back

Proof search in Lean can absorb unlimited time. The budget is fixed in advance and the outcome is reported either way.

**Budget per claim: 6 compile attempts** with `lean_check.py` (a search tactic such as `exact?` counts as an attempt), or 20 minutes of wall time, whichever comes first. A plan with lemmas gets the budget per lemma.

Each attempt is driven by the compiler's output, not by rereading the proof:

1. Read the first error and the goal state it shows; fix that error only.
2. "unknown identifier / constant": search Mathlib for the lemma; never retry a guessed variant blindly.
3. Unsolved goal after automation: print it, split it into `have` steps, and close each with the smallest tactic that works.
4. Type mismatch in a coercion (`ℕ`/`ℝ`, `NNReal`/`ℝ`, `ℝ`/`ℂ`): `push_cast`, `exact_mod_cast`, `norm_num`, or restate the intermediate with explicit casts.
5. Timeout or memory kill: the tactic is searching too widely; replace `simp`/`aesop` by `simp only [...]` or explicit rewrites.

A structured fallback before giving up: prove the main statement from `sorry`-stated lemmas (this checks that the decomposition composes), then attack the lemmas one by one. Each lemma's status is reported separately; the main result is Lean-verified only when no lemma has `sorry`.

**When the budget is spent:**

- Run the numeric route on the claim (and on any lemma left open), if not done yet.
- Report the claim as **numerically tested** or **unverified**, with "Lean proof not found within 6 attempts; Lean statement compiles" and the last error. A compiling statement with `sorry` is a typechecked formalization, not a verification.
- Never weaken the statement to make a proof go through without reporting it as a different, weaker claim.

If the negation looks true (numerics found a counterexample), stop proving; try to prove the negation in Lean or report the counterexample as the result.

Anti-pattern: an open-ended loop of edits, or a final "the proof should go through with more work" reported as verified.
