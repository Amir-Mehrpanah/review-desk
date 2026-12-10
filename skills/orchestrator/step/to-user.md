# Report: to the user

The report is concise and numbered, so the user can refer to each item.

## Contents, in order

1. The result: where the finished unit is, and what changed in it, in the calling skill's form.
2. The number of rounds used to converge, or that the cap was hit and what is left.
3. One line per user request: how it was resolved.
4. Numbered questions, only for decisions that are the user's to make, and only about the units in
   this run. TASTE items, at most, as a short list.

## Never in the report

- Anything the user has already settled, asked again in any form.
- A list of open research questions; ambiguity may stay open.
- Parked items for other units; they stay in the ledger.
- Items the orchestrator settled itself, except as changes made.

## Workflow code

- Collecting the rounds, the request outcomes and the for-user items from the ledger, and any
  measured counts the calling skill reports.

## Judgement (orchestrating model)

- Which remaining items are genuinely the user's call, and how each request was resolved, in one
  line.
