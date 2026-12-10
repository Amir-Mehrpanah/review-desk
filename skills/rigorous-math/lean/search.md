# Finding Mathlib lemmas instead of guessing names

Mathlib names change between versions and guessed names are the commonest cause of failed compiles. Every lemma name used in a proof is either found by a tool or confirmed with `#check` before it is relied on. Search locally; do not send claim text to outside search services.

Let `M=~/.local/share/rigorous-math/lean/.lake/packages/mathlib/Mathlib`.

1. **Grep the pinned sources** for the concept and read the statement found:
   `grep -rnE "(theorem|lemma) [A-Za-z_.]*trace_eq_sum" $M | head`, then `sed -n 'L,+8p' FILE`.
   Search by the objects involved (`PosSemidef`, `eigenvalues`, `gaussianReal`, `isLittleO`, `HasDerivAt`), not by an expected name.
2. **Ask Lean** inside a check file; `lean_check.py` returns the suggestions in `infos`:
   - `exact?` closes a goal from one library lemma and prints `Try this: exact ...`;
   - `apply?` lists lemmas whose conclusion matches the goal;
   - `rw?` lists rewrites; `simp?` prints the simp set it used;
   - `#check @Name` prints the exact statement and implicit arguments.
   Replace the search tactic by its suggestion before the final check: a file still containing `exact?` is not a finished proof.
3. **Naming conventions** help to grep: a conclusion `a ≤ b` is named `..._le_...`, hypotheses after `_of_`, namespaces follow the head type (`Matrix.PosSemidef.trace_nonneg`, `Real.exp_pos`). Dot notation works: with `hA : A.PosSemidef`, `hA.trace_nonneg` is `Matrix.PosSemidef.trace_nonneg hA`.
4. **Automation to try before a long manual proof**: `simp`, `ring`, `field_simp`, `linarith`, `nlinarith [sq_nonneg (a - b)]`, `positivity`, `gcongr`, `norm_num`, `fun_prop`, `measurability`, `aesop`.

If the concept itself (not only the lemma) is missing from Mathlib, say so: the claim cannot be stated faithfully in Lean at this Mathlib version, and the route changes.

Anti-pattern: writing a proof from remembered lemma names and iterating on "unknown identifier" errors.
