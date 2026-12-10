# Numeric route: a real search for a counterexample

Use for inequalities, bounds, rates and identities that Lean and SymPy did not settle, and alongside Lean on every claim, because a counterexample found in seconds saves a failed proof search. A numeric check is a test: it tries to break the claim. Passing is evidence on the tested domain, never proof.

Tools, with `S=~/.claude/skills/rigorous-math/scripts` (each re-runs itself under the verification venv):

- scalar inequality or rate: `python3 $S/check_bound.py "LHS" "RHS" n=1:1e6 d=1,2,10,100 --integer n,d --seed 0`;
- scalar identity: `python3 $S/check_identity.py "LHS" "RHS" --domain x=lo,hi --seed 0`;
- matrices, vectors, functions, distributions: a claim file with `DOMAIN`, `sample(rng)`, `slack(**x)` (>= 0 exactly when the claim holds), `edges()` and `project(x)`, run with `python3 $S/check_property.py claim.py --seed 0`.

Requirements for a test that counts:

1. **Domain = the claim's hypotheses.** Sample exactly the stated class (e.g. symmetric PSD, not any matrix; all dimensions allowed, not only `n = 3`). Sampling a narrower class tests a weaker claim; say so if unavoidable.
2. **Edge cases** in `edges()` or the ranges: boundaries, zero, rank one, identity, repeated eigenvalues, `n = 1`, very large and very small scales, a parameter at the limit of its hypothesis.
3. **Adversarial search**: keep the default search that pushes towards the smallest slack, and give `project()` so it can move within the domain.
4. **Tolerance** stated and justified by the arithmetic (relative, about 1e-9 in double precision; tighter with the 30-digit scalar scripts). A violation near the tolerance is re-checked at higher precision before it is called a counterexample.
5. **Seed** fixed and reported, with the number of points and the smallest slack seen.
6. **Expectations and probabilities** estimated by Monte Carlo carry sampling error: compare against the bound with a confidence margin, or compute the quantity exactly (quadrature, closed form) instead.
7. **Asymptotic claims** cannot be tested at the limit. Test the explicit nonasymptotic form with a named constant over several orders of magnitude, and report the constant that was needed.

Report: tool, domain, edges, seed, points, tolerance, smallest slack, verdict line, and "numerically tested: evidence, not proof".

Anti-pattern: a handful of hand-picked points in a comfortable region, reported as a check of the claim.
