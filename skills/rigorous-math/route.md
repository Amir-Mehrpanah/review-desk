# Choosing the verification route

Three tools, in decreasing strength: **Lean** (a kernel-checked proof of the formal statement), **symbolic** (SymPy reduces a difference to zero), **numeric** (a seeded randomized and adversarial counterexample search). Run the numeric search first on every claim it can express: it costs seconds, and a counterexample ends the matter before any proof is attempted. Then take the strongest route that fits.

**Lean is the right route** when all three hold: the claim is an exact mathematical statement (not an approximation, not about a trained model or a dataset); its objects already exist in Mathlib (found by searching, not assumed); and it matters enough to spend the attempt budget (six compiles, about ten seconds each once Mathlib is loaded, up to two minutes for a library search). In this field that has been practical, within the budget, for:

- algebraic and field identities over the reals, including `exp`, `log`, powers;
- derivative identities of explicit functions of one variable (`HasDerivAt`, `deriv`);
- trace and eigenvalue statements for symmetric or positive semidefinite matrices (trace, eigenvalues, spectral theorem, Rayleigh-type bounds);
- Gaussian facts: the Gaussian integral, its Fourier transform, convolution of Gaussian measures, Gaussian smoothing of a bounded function;
- probability inequalities that Mathlib states: Markov, Chebyshev, Hoeffding for independent bounded variables;
- little-o and big-O comparisons between standard functions (`log`, powers, `exp`).

**Lean is costly** (expect to use the whole budget) for gradients and Fréchet derivatives in several variables, and for anything that moves between `Matrix` and `EuclideanSpace` or between `ℝ`, `NNReal` and `ℂ`. Try it, and fall back when the budget runs out.

**Lean is the wrong route** for: claims about a specific network architecture or a training procedure (Mathlib has no such definitions, and a home-made definition moves the risk into the definition); Hessians of composite models (Mathlib has no Hessian object; second derivatives need iterated `fderiv`); claims with unspecified constants ("for some C", "up to log factors") until the constant is made explicit; statements that are approximations ("≈"). Use symbolic and numeric checks for these, or report them unverified.

**Symbolic** fits closed-form identities in a fixed dimension: expansions, derivatives, gradients and Hessians of an explicit formula (`sp.diff`, `sp.hessian`), series coefficients, integrals with a closed form.

**Numeric** is the companion of every route and the only route for: bounds tied to specific distributions or explicit constants; claims about networks (finite differences on random weights against the claimed gradient or Hessian); nonasymptotic forms of rates.

**Neither** may settle a claim: a pure limit statement whose functions are not in Mathlib, a claim over an infinite-dimensional class no sampler covers. Report it **unverified** and state which route was tried and why it failed.

A claim may take two routes (Lean for the clean core, numeric for the constants); each part gets its own label.

Anti-pattern: choosing the route that is easiest to report rather than the strongest one that fits, or skipping the numeric search because a proof is expected.
