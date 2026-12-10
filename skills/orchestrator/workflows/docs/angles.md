# Pausing for angles and resuming

A workflow cannot wait for hours, so a run that reaches a unit with angles and no choice saves the goal data and
returns `status: "waiting-for-angle-choice"`, the waiting units with their review-page ids (`plan:<id>`), and
the resume text. On the review page choose, edit or add an angle on the plan node; or comment on the unit ("like A2 but ..."): an agent decides
whether that asks for variants of one angle, a new set, or is unclear (then it is noted for the user). Then
run the same script with `unit` set to the run's unit and a new `nonce`. Do not pass `resumeFromRunId` for this: its cache
would replay the old reading of the choices. Use it only to continue a run that crashed.

The review desk shows each plan node with its goal data and places a paragraph by its marker line. The engine
talks to it through its CLI only (with `--config` when `desk.config` is given):

| when | command |
|---|---|
| paragraph written | `review-desk plan status PROJECT ID trial` (a done node is never changed); a new paragraph's plan node is not made through the desk but by `wfstore.py add-unit` |
| angles ready | `review-desk angles add PROJECT plan:<id> "label: summary" --outline TEXT --round N --rank K --ref <angle id>` (prints `UNIT: N proposal(s); added ID`; the id goes to the angle's `desk_id`) |
| after a save | `review-desk publish PROJECT --plan-only` (rereads the plan tree and goal data, no TeX run) |
| on resume | `review-desk angles status PROJECT UNIT... --json`: `{units: [{unit, chosen, proposal, statement, outline, proposed_by, chosen_by, edited, ref, round, comments: [{id, author, text}]}]}`; comments are the open threads on the node, Claude's messages left out |

A chosen angle that Claude proposed and nobody edited becomes `angle.chosen = <id>` (matched by `desk_id` or
`ref`); anything else becomes the user's own text. Read the choices by hand with the same `angles status`
command, or `review-desk angles choices PROJECT`.
