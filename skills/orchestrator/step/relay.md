# Relay: what each role receives

Every role's rule text comes from the relay. The orchestrator fixes the descriptor; the role never
chooses one, never opens a skill file, and never gets a summary of a skill. `R=~/.claude/skills/relay/scripts/relay.py`.

## Procedure

1. Descriptor. When the role and step are known from the task record or the plan node, build the
   descriptor directly from them. When the task is free text, classify it with a small model: give it
   the relay's classifier instructions, the request and `python3 $R describe <skill>` for each candidate
   skill, and constrain its output with the schema from `python3 $R schema --output <skill> ...`.
2. Resolve every skill the role needs in one call:
   `python3 $R resolve <skill> dim=value ... + <skill2> dim=value ...`,
   or `python3 $R resolve --from <classifier-output.json>`.
3. Give the role its rules in one of two forms, in their own labelled section of the brief: the
   output pasted verbatim and whole (no trimming, reordering, rewording or summarising), or the
   exact `resolve` command with that descriptor, which the role runs first and applies as its rules.
4. The last line of the output is the manifest (file count, line count, content hash). Record it in
   the ledger against the role and the round, so that what each agent received can be audited. A
   role given the command returns the manifest hash it got; a different hash stops the work.

## Failures

- Exit 2 (unknown skill, dimension or value): fix the descriptor; never drop the dimension to make
  the call pass.
- Exit 3 (broken skill) or a failed `check`: stop briefing that role and report it to the user.
- Exit 4 (unclassifiable): decide the descriptor from the task record, or ask the user.
- A brief is never sent without its rule text or its resolve command.

## Workflow code

- Building descriptors from plan nodes, calling `resolve`, putting the output or the command in the
  brief, storing the manifest and checking the hash a role returns.
- Running the classifier with the schema-constrained output.

## Judgement (orchestrating model)

- What to do on an unclassifiable request.
