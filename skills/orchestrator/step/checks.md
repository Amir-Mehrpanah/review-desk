# Checks: before the report

Before reporting, mechanical checks run on the finished change. They are run by tools, never judged
by eye, and the report waits for them.

## Checks

1. The change touches only the units in scope.
2. Nothing is committed; the user commits.
3. Every check the calling skill adds for its domain.

## When a check fails

- A change outside the scope: the orchestrator edits nothing itself. An agent undoes the
  out-of-scope part, and the orchestrator records it in the ledger as parked for the unit concerned.
- A commit made during the run: stop, and tell the user what was committed; do not rewrite history.
- A failed domain check: send it to the writer as a BLOCKING item, within the round cap.
- A check that still fails at the cap is reported as failed, with its output, never hidden.

## Workflow code

- Running every check, collecting its output, holding the report until all pass or are reported as
  failed, and undoing out-of-scope parts of a change.

## Judgement (orchestrating model)

- Whether a failure is the writer's to fix or the user's to decide.
