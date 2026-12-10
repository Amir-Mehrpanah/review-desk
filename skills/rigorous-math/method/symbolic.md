# Symbolic route: SymPy

Use for a closed-form equality between expressions: an expansion, a derivative or Hessian entry of an explicit formula, a series coefficient, a definite integral with a closed form, a scalar or fixed-size matrix identity.

Run, with `S=~/.claude/skills/rigorous-math/scripts` (the scripts re-run themselves under the verification venv when SymPy is missing):

```
python3 $S/check_identity.py "LHS" "RHS" --positive s --domain x=-5,5 --seed 0
```

Exit 0: `simplify(LHS - RHS)` is zero and no sampled point disagrees; label **symbolically verified**. Exit 2: simplification inconclusive but every point agrees; label **numerically tested**, not verified. Exit 1: a counterexample; label **refuted** after checking it is not a branch cut or a point outside the claim's domain.

For anything the script does not take (derivatives, matrices of symbols, integrals), write a short SymPy script and print `simplify(lhs - rhs)`; derivatives with `sp.diff`, Hessians with `sp.hessian`, integrals with `sp.integrate` and a check that the result is not left unevaluated. Keep the script in the report.

What a SymPy zero does and does not establish:

- Symbols are complex unless declared; `sqrt(x**2) = x` fails for complex `x` and holds only with `positive=True`. Declare exactly the assumptions the claim states, no more.
- `simplify` cancels common factors without recording that the factor must be nonzero, so an identity may fail where a denominator vanishes. List those points and check them separately.
- A nonzero or unevaluated result is not a disproof: simplification is incomplete. Fall back to the numeric route, then to Lean if the identity matters.
- An expression with a general dimension `n` (a sum to `n`, an `n x n` matrix) is checked only for the sizes instantiated; that is a numeric test in `n`, and is labelled so.

Anti-pattern: reporting an identity as verified because SymPy simplified it under assumptions stronger than the claim's.
