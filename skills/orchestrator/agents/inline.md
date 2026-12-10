# Inline: no subagents

When no subagents are available, the orchestrating agent runs every role itself, as separate,
clearly labelled passes in sequence (for example Writer, Critic, Math check, Filter, then repeat).

## Rules

1. Before each pass, re-read only that role's resolved rule text and judge only what that role
   judges.
2. The filter is its own pass, after the critic passes, never mixed into them.
3. The blind pass reads the unit's text alone: set the purpose, the goal, the briefs and the history
   aside, and write the inferred purpose before comparing it with the stated one.
4. This is weaker than a fresh agent, so be strict: if the inferred purpose needed the brief or the
   history to come out right, count it as a mismatch.
5. The ledger, the round cap, the checks and the report are kept exactly as with subagents.
6. Mechanical edits that need no judgement (a rename, a config value, a fully decided one-line fix,
   a commit, a restart) are done directly, outside any pass; work needing judgement is done only
   inside its labelled role pass.
7. Ask the user only when instructions conflict or are unclear; otherwise decide, deliver, and
   report the choice.

## Workflow code

- None beyond what the run already has: the passes are sequential, labelled and counted against the
  same cap.

## Judgement (orchestrating model)

- Every pass, which is why each pass re-reads only its own rule text.
