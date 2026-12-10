# Proving a stated proposition

Use when the statement is already formal ("prove P", "show that", "derive"). Proof search is path-finding, and most paths are dead ends. Committing to the first idea is the main failure mode; the cost of backtracking after twenty steps is much higher than the cost of surveying first.

**Step 1. Restate formally.** Fix notation, quantifier order, and the type of every object. Ambiguity in quantifier order is a frequent source of false proofs.

**Step 2. Survey attacks before descending.** List two to four routes. For each, give only the first two or three steps and a one-line assessment of where it is likely to get stuck. Do not develop any route in depth yet. Questions that generate routes:
- Is a more general statement easier? Extra structure sometimes obstructs induction.
- Is there a dual, contrapositive, or variational form?
- Is there a representation in which the problem is mechanical? (Transform domains, change of basis, generating functions, spectral decomposition, a probabilistic or geometric reformulation.) Choose the reformulation that fits the problem at hand rather than a habitual one.
- Does a standard technique apply directly (induction, extremal argument, symmetrization, coupling, duality, concentration)?

Present the routes and let the user choose. If the user has asked for autonomy, choose one and state why the others were dropped.

**Step 3. Work forward, backward, or both.** Backward reasoning - starting from the target and finding statements that would imply it - is often more effective, especially for inequalities. If working backward, say so explicitly, because a reader who assumes forward flow will find the text incoherent. For long proofs, advance a few steps from the hypotheses and a few steps back from the conclusion, and name the gap that remains to be closed.

**Step 4. Checkpoint every three to five steps.** Do not emit a long derivation in one turn. Produce three to five steps, then stop and say explicitly that everything up to that point should be checked before continuing. Errors compound: a mistake at step 4 makes steps 5-20 wasted reading. Ending a turn mid-proof is correct behavior here, not an incomplete answer. Whenever a turn ends mid-argument, close with this block so the state of the proof is unambiguous:

```
Steps 1-4 established: <statement reached>
Verification: <per step: label and tool (Lean / SymPy / numeric), and what was not checked>
Remaining gap to target: <what is still needed>
Please confirm before I continue.
```

**Step 5. Factor as you go.** Prefer short proofs. A proof longer than roughly a dozen steps is usually a proof that has not been factored yet. Ask whether a contiguous block of steps can be isolated as a lemma, proved separately, and cited. When a block of steps is self-contained, extract it as a lemma with its own statement, and continue the main argument by citing it.

Anti-patterns:
- Producing a complete proof in one turn with no verification checkpoints.
- Committing to the first proof idea without surveying alternatives.
- Working backward without saying so.
