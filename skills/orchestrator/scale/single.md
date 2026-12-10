# Single unit: the order of a run

A run on one unit goes through its steps in this order. Each step is entered only when the one
before it has finished.

1. Setup: the task record.
2. Angles, when the unit is planned from a goal: the user's choice, then decomposition.
3. Writer round: one writer, briefed.
4. Critics and, when the unit needs one, the math check, on the writer's output, in parallel.
5. Filter and ledger.
6. Converge: back to step 3 with the surviving items, stop, or restart from the purpose.
7. Blind reader, once; a mismatch returns to step 3 within the round cap.
8. Checks.
9. Report.

## Workflow code

- The whole order above: entering each step, running the critics in parallel, looping between steps
  3 and 6, the cap, and waiting on the angle choice.

## Judgement (orchestrating model)

- Everything inside steps 1, 5, 6, 7 and 9: the record, the filter, the decision to restart, the
  comparison with the goal, and what reaches the user.
