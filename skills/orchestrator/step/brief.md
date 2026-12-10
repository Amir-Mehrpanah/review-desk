# Brief: briefing a role

The orchestrator does none of the roles' work itself. Each role receives a brief: a filled template,
never a paraphrase of one.

## Slots of a brief

1. Purpose (one sentence), for every role except the blind reader, who never sees it.
2. Location of the unit and its fixed boundaries.
3. User requests, verbatim and numbered.
4. User terms, quoted exactly; never paraphrased, since paraphrase is how roles drift from the
   user's choices.
5. User decisions already settled, marked as not to be undone or re-asked.
6. The point homes of the document (where each point is made in full), for every role except the blind
   reader, so that no unit makes a point that belongs to another; a cross-reference to the home is allowed.
7. From round 2: the ledger (items not to raise again) and the scope (only what the last round
   changed, plus whether each applied item is resolved).
8. The role's rules: the relay output pasted whole, or the exact resolve command with the
   descriptor the orchestrator fixed (`relay.md`).
9. What the role returns, and that it returns nothing else.

## Role boundaries

- Critics and the math check never edit the unit. A critic may raise a doubt about the mathematics
  but does not settle it; the doubt goes to the math check.
- The writer of later rounds receives only the surviving items, each with its fix direction, and the
  settled items it must not undo; it changes only what those items need.
- A brief never lets a role choose a descriptor or open a skill file.

## Workflow code

- Filling the slots from the task record and the ledger, assembling the prompt, spawning the agent.
- Computing the round-2 scope from a tool-made diff.

## Judgement (orchestrating model)

- The fix direction attached to each item sent to the writer.
- Which context outside the unit a role needs (definitions it depends on, cited sources).
