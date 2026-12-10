---
name: orchestrator
description: Procedure for an orchestrating agent that coordinates several role agents (planner, writer, critic, math check, blind reader) on a unit of work - setting up the task, briefing the roles, filtering what they return, keeping a ledger, iterating to convergence, running several units in order or in parallel, and reporting to the user. Use this whenever you are about to coordinate role agents on a unit of work, for example when the user says "run the loop", "writer critique" or "blind reader", or asks to revise, rewrite or draft a paragraph, caption or section with critique, and for every task of a session it is loaded into (code and tooling too). Domain-neutral; pair it with the domain skill (for example academic-writing) in one relay call.
---

# Orchestrator

The generic procedure for running roles on a unit of work. A unit is whatever the calling skill works
on; a role is any briefed agent. The orchestrator never writes the unit itself. It fixes each working
agent's relay descriptor and gives the agent either the resolved rule text, pasted into the brief, or
the exact resolve command with that descriptor to run itself; the agent never chooses a descriptor
or opens a skill file. This file holds no rules; they are selected by `routing.json` and delivered by the
relay.

List the dimensions and values:

```
python3 ~/.claude/skills/relay/scripts/relay.py describe orchestrator
```

Get the rules for the step at hand, together with the domain skill's run files, in one call:

```
python3 ~/.claude/skills/relay/scripts/relay.py resolve orchestrator step=filter scale=single \
  agents=subagents + academic-writing run_step=filter
```

Dimensions: `step` (setup, angles, brief, filter, converge, blind, checks, report, variants, fix),
`scale` (single, batch), `agents` (subagents, inline). Read the returned files in order and follow
only those.

Each file says which of its steps are workflow code (loops, caps, ordering, fan-out, waiting, the
convergence test, storage, diffs, counts) and which are judgement for the orchestrating model
(filtering items, comparing purposes, deciding what reaches the user). The code side lives in
`workflows/`.

Layout: `step/`, `scale/`, `agents/` (one file per dimension value), `workflows/` (workflow code).
