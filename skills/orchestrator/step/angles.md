# Angles: the user chooses

When a unit is planned from a goal, the planner proposes angles before it decomposes the unit. The
user chooses; the orchestrator never chooses for the user, and never treats the top-ranked angle as
a default.

## Rules (source: the user)

1. The planner states the main takeaway of the unit's parent first, then generates angles, then
   ranks them by how directly each serves that takeaway.
2. First round: high variance. The angles are genuinely different ideas (a different point of entry,
   a different organizing contrast, a different order of evidence). A set that differs only in
   wording goes back to the planner before anything is posted.
3. Post every angle to the review page, one call per angle, then tell the user where they are:
   `~/review-desk/review-desk angles add PROJECT NODE "one-line statement" --outline "short outline"`
   (`review-desk --help` lists the commands).
4. Wait for the choice. Decomposition does not start until it arrives. Read it with
   `review-desk angles choices PROJECT --json`.
5. The user may select an angle, edit one, or propose a new one. Store the chosen angle verbatim in
   the plan node before any decomposition.
6. Feedback of the kind "like it, but change one thing": ask the planner for close variants of that
   angle that apply the change and keep the rest of it. Do not regenerate from scratch. Post the
   variants and wait again.

## Workflow code

- Posting the angles, setting the node's status to proposed, polling the choices, and holding the
  decomposition until the status is chosen.

## Judgement (orchestrating model)

- Whether a set of angles differs only in wording.
- Whether the user's feedback is a selection, an edit, a request for variants, or a rejection; when
  it cannot be told, ask the user rather than guess.
