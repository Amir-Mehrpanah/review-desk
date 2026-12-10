# Formal text you wrote: LaTeX conventions and self-verification

Emit formal text as LaTeX - `amsthm` environments (`theorem`, `lemma`, `assumption`, `proof`) for statements, display math for anything that would be unreadable inline, so it can be pasted into a paper without retyping. Prose commentary, route surveys, and verification reports may be plain text; the mathematical content itself should not be. State quantifiers explicitly. Give constants names rather than leaving them implicit.

**Keep a derivation in one `align`.** A chain of manipulations is a single object and belongs in a single `align` environment with the relation symbols vertically aligned. Splitting it into three separate display equations joined by prose destroys the alignment, hides which quantity is being transformed, and makes the chain harder to check step by step.

**Justify each relation on the symbol itself.** When a step depends on an assumption, an earlier equation, or a named property, annotate the relation rather than explaining it in a following paragraph:

```latex
\begin{align}
  \mathbb{E}\|\hat{\theta} - \theta\|^2
    &\overset{(\ast)}{=} \operatorname{tr}(\Sigma) + \|b\|^2 \\
    &\overset{\text{(19)}}{\le} \frac{d\sigma^2}{n} + \|b\|^2 \\
    &\overset{\text{(A2)}}{\le} \frac{d\sigma^2}{n} + \varepsilon^2 ,
\end{align}
```

with a short legend immediately before or after the block stating what each marker refers to. This keeps the derivation readable as a unit and makes the dependency of each step explicit, which is what a check that statements and steps connect operates on.

**Verify your own output.** Formal text produced while proving, formalizing or planning is subject to exactly the failure modes that verification of a mathematical text exists to catch. Before presenting any formal text you have written yourself, run that verification on it: build the dependency graph and check acyclicity, check that the lemma statements as written compose into the target, check that no step uses more than the stated hypotheses, and run each identity and bound through the tool its route calls for (Lean, SymPy, numeric search).

Report the outcome alongside the text, in the per-node report format delivered with this file. Text that has not been through this pass is labelled unverified rather than presented as finished; each step carries the label its tool returned. This is not optional politeness: self-produced proofs get no presumption of correctness, and skipping the pass is how a wrong sign reaches the user.

Anti-patterns:
- Breaking one derivation into disconnected display equations instead of a single aligned chain, or justifying steps in trailing prose instead of on the relation symbol.
- Presenting self-written formal text without running the verification pass on it.
