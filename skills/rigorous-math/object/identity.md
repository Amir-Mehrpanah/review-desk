# Identities and symbolic steps

**Mechanize every nontrivial equality** - expansion, differentiation, series, integral, matrix identity - rather than checking it by inspection. Symbolic manipulation done by eye is the single largest source of silent error.

1. State the identity with its domain: which symbols are real, positive, nonzero, which dimension, which branch of `sqrt` or `log`.
2. Run the symbolic check: `python3 ~/.claude/skills/rigorous-math/scripts/check_identity.py "LHS" "RHS" --domain x=lo,hi`. It also tests the identity at the domain edges and at seeded random points in 30-digit arithmetic, so a wrong identity usually comes back with a counterexample.
3. For a derivative, Hessian, integral or a matrix identity with symbolic entries, write a short SymPy script and keep it in the report.
4. When the identity is a step a result rests on and its objects exist in Mathlib (real functions with `exp`, `log`, powers; `deriv` of a one-variable function; matrix trace), a Lean proof is also within reach and gives the stronger label.
5. An identity in a general dimension `n` (a sum to `n`, an `n x n` matrix of symbols) checked at a few sizes is numerically tested in `n`, not symbolically verified; a Lean proof covers all `n`.

Report the label the tool gave, the command, and its verdict line.

Anti-pattern: asserting an algebraic identity that was never checked by a tool.
