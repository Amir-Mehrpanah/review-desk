# Converge: send back, stop or restart

After each round of critics and filtering, the orchestrator decides what happens to the unit.

## Rules

1. Surviving BLOCKING items go back to the same writer, not a new one, with only those items.
2. Each round, critics judge only what the last writer round changed, plus whether each applied item
   is resolved. The math check reruns whenever the mathematics changed.
3. Approved text is frozen: after the first draft, a sentence the writer changed without a request
   or item asking for it is restored verbatim, as an item sent back without filtering.
4. The unit has converged when a round returns no new BLOCKING item and every applied item is
   resolved. Record the number of rounds used.
5. Cap: writer rounds up to twice the unit's sentence count, recounted each round. When the cap is
   hit, stop and report what is left; a unit never loops silently.
6. A unit that has missed its purpose over several rounds is written fresh from the purpose, not
   patched again.
7. Open suggestions on text an agent wrote are settled by the orchestrator: applied, or rejected with
   a reason. Only items that touch the user's own final wording or a real decision of the user's
   reach the user.

## Workflow code

- The loop, the round counter, the cap, scoping critics to the diff, listing unasked changes, rerunning the math check when
  the mathematics changed.
- The convergence test of rule 4, read from the ledger.

## Judgement (orchestrating model)

- Whether a unit has missed its purpose and must be written fresh.
- Settling open suggestions on agent-written text.
- Which remaining items reach the user.
