# Bounds and asymptotic claims

An inequality is tested by trying to break it, over the whole domain its hypotheses allow, before any proof is attempted.

1. State it formally: both sides, every parameter with its range (integer or real, open or closed), the quantifier order, and the constants as named symbols.
2. Search for a counterexample: `python3 ~/.claude/skills/rigorous-math/scripts/check_bound.py "LHS" "RHS" n=1:1e6 d=1,2,10,100 --integer n,d` for scalar bounds; a claim file with `check_property.py` for matrices, vectors and distributions. Include the edges of every range and keep the adversarial search on.
3. If no counterexample appears and the objects exist in Mathlib (matrix trace and eigenvalues, standard real functions, Markov, Chebyshev, Hoeffding), attempt a Lean proof within the attempt budget.

For an asymptotic claim:

- Make the constants explicit: "`f(n) = O(g(n))`" becomes "`f(n) <= C g(n)` for `n >= n0`" with `C` and `n0` named. Test that form over several orders of magnitude and report the smallest constant that held on the tested range.
- A numeric test never reaches the limit, so it cannot establish an asymptotic claim: it can refute the explicit form or support it on the tested range. Say which.
- Little-o and big-O between standard functions (`log`, powers, `exp`) are stated directly in Mathlib (`Asymptotics.IsLittleO`, `IsBigO`) and are practical Lean targets.

Report the domain, edges, seed, tolerance, smallest slack (with where it occurred), and the label: Lean-verified, numerically tested (evidence, not proof), refuted, or unverified.

Anti-pattern: spot-checking a bound at a few comfortable points and reporting it as checked.
