# Blind reader: answers against the goal

The blind reader runs once, after the writer rounds have converged or hit the cap. It is a fresh
agent given only the location of the unit: no purpose, no goal, no history, no rules.

## Comparing its answers with the goal

1. Put the reader's stated purpose next to the unit's purpose or goal, and judge each answer:
   match, partial or mismatch, quoting both sides.
2. A purpose that does not match the goal, or an answer that restates details instead of giving a
   purpose, means the unit is not done: it goes back into the loop.
3. A failure of the goal or of the main point goes to the role that set it (the planner, when the
   unit was planned); a failure of wording or of a reference goes to the writer.

## Confusions the reader reports

- About text unchanged in this run: parked in the ledger.
- About text changed in this run: an item for the writer, filtered like a critic's item.
- Touching one of the user's own concerns: surfaced to the user, whichever text it is about.

## Workflow code

- Spawning the reader with nothing but the location, once per unit, after the writer rounds.
- Routing the outcome back into the loop, subject to the same round cap.

## Judgement (orchestrating model)

- The comparison itself, and which confusions touch the user's own concerns.
