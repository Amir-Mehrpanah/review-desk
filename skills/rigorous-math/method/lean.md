# Lean route: Lean 4 with Mathlib

A Lean proof is checked by Lean's kernel, so a verified result does not depend on anyone reading the proof. It establishes the Lean statement exactly; whether that statement is the paper's claim is a separate check, done every time.

**Set-up** (once per machine, user space, about 11 GB of disk): `bash ~/.claude/skills/rigorous-math/scripts/setup_verification.sh`. It installs elan, a shared Lake project with a pinned Mathlib filled from the prebuilt cache, and the Python venv; versions are in `~/.local/share/rigorous-math/VERSIONS.txt`, which the report cites.

**Run** one file or snippet; nothing else in the project is rebuilt:

```
python3 ~/.claude/skills/rigorous-math/scripts/lean_check.py claim.lean
python3 ~/.claude/skills/rigorous-math/scripts/lean_check.py --snippet 'theorem t (a b : ℝ) : 2*a*b ≤ a^2+b^2 := by nlinarith [sq_nonneg (a-b)]'
```

A snippet without `import` gets `import Mathlib`. Default limits: 600 s and 4 GB of anonymous memory; at most two checks run at once per machine and others wait. A check takes about half a minute to a minute, mostly loading Mathlib, so batch several lemmas into one file.

**Read the JSON verdict, not the proof:**

- `verified: true` is the only result labelled **Lean-verified**. It requires a clean compile, no `sorry`/`admit`, no declared `axiom`, every theorem found, and `axioms` within `propext`, `Classical.choice`, `Quot.sound`.
- `nonstandard_axioms` non-empty (e.g. `sorryAx`, `Lean.ofReduceBool` from `native_decide`, a user axiom): not verified; report the axiom.
- `compiled: true` with `contains_sorry_or_admit: true`: the statement typechecks, the proof is open. Useful for formalizing and for checking that lemmas compose; label the open parts **unverified**.
- `errors`: the compiler's messages with line numbers; `infos`: suggestions from `exact?`/`apply?`; `killed`: `timeout` or `memory`.

**Report** for each Lean-checked claim: the informal claim, the full Lean statement beside it, the hypothesis-by-hypothesis correspondence, the verdict fields `verified`, `axioms`, `seconds`, and the Mathlib commit. The proof script goes in an appendix or file; the reader needs the statement, not the tactics.

**Faithfulness remains open until checked.** The orchestrator gives a second agent only the Lean statement and asks for a plain-English reading; differences from the informal claim in scope, quantifiers, constants or hypotheses are reported. A Lean proof of a mis-stated theorem is the main way this route misleads.

Anti-pattern: saying "Lean-verified" for a file that compiled with `sorry`, or for a statement that was weakened to make the proof go through.
