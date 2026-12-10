# Setup: from request to task record

Before any role is briefed, the orchestrator turns the user's request into a task record. No role
is spawned until the record is complete.

## Judgement (orchestrating model)

1. Takeaway (the purpose): one declarative sentence of what the reader must come away with, about the
   unit's content. Take it from the user's defence of the text, else derive it from the text itself.
   When the unit is produced from a plan, it is the plan node's goal. It is never the edit task:
   what the user wants changed is a request (item 2), even when it is the only thing the user said.
2. Requests: collect every user request verbatim, including requests left inside the source itself,
   and number them. Never paraphrase a request.
3. Decisions: list what the user has already settled (choices, kept wording, rejected options).
   These are binding for every role and are never re-asked.
4. Terms: list the user's key terms exactly as the user wrote them.
5. Known violations: list rule breaches already visible in the unit, or "none".
6. Scope: only the unit asked for is produced. Fix its boundaries now; they do not move during the run.
7. A request that needs several changes is answered with a plan first, sent to the user before any
   role runs. Anything larger than what was asked is proposed, never applied.
8. Roles: decide which roles the unit needs (for example a math check only when the unit holds
   equations, derivations, cited constants or quantitative claims), and the `scale` and `agents`
   values of the run.

## Workflow code

- Storing the record as one JSON file per unit, beside its ledger.
- Diffing the user's latest version against the previous one with a tool, when the user has edited
  the unit, so that setup works from the diff and not from memory.

## Record fields

takeaway; location and boundaries; requests (numbered, verbatim); decisions; user terms; known
violations; roles; scale; agents; the calling skill's own fields.
