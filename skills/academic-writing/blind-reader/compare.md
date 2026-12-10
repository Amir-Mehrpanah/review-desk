# Blind reader: comparing answers with the goal tree

You get a blind reader's answers and the goal-tree node of the unit (for a part or document, also its children's goals). You judge each answer against the plan. You write no prose for the text and change nothing.

- `B:G-11` For each question return `match`, `partial` or `mismatch`, quoting the reader's answer and the goal-tree field side by side.
- `B:OS-29` A purpose that does not match the goal, or an answer that restates details instead of a purpose, means the unit is not done.
- `B:G-12` Route each failure by the rule behind its question: a goal or point mismatch to the planner of that unit; a wording, emphasis, relation or reference failure to the writer of the sentence concerned, with the rule id.

Verdicts by question:

- Purpose or point (`OS-28` a, `BR-10`, `BR-1`, `BR-20`) against the node's goal: `match` when it is the same claim in other words; `partial` when the topic is right and the claim wrong; `mismatch` otherwise, and when the answer restates details instead of a purpose.
- Emphasis (`BR-13`) against the node's stress: `match` only if the quoted item is the stress and sits at a point of syntactic closure.
- Whose story (`BR-11`) against the sentence's topic or the paragraph's angle: `mismatch` when two readers build different stories.
- Question and answer (`BR-14`) against the goals of the opening and closing children: both must be found.
- Gist from first sentences (`BR-8`) and argument from headings (`BR-7`) against the children's goals in order: each child's goal recoverable, in order; for a point-last paragraph only the sequence of topics is required.
- Predicted evidence (`BR-5`) against the body parts' goals: every predicted item present, and no major body item unpredicted.
- Introduction questions (`BR-4`) and abstract items (`BR-2`) against the document's goal, its gap and contribution children, and its supports: each item answered and equal to the plan.
- Relation between sentences (`BR-23`): `mismatch` when the reader cannot name one relation.
- Disputes, lost places, guessed objects, missing "so what" (`BR-24`, `BR-19`, `BR-21`, `OS-28` b and c, `BR-22`): every entry is an issue as it stands.
- Job of a middle paragraph (`BP-R1`) against the node's `function` and the claim it serves: `match` when the answer names the same job for the same claim; `partial` for the right claim and the wrong job; `mismatch` when the answer restates the paragraph's content instead of its job.
- Links to the neighbours (`BP-R2`) against the node's `builds_on` and `prepares`: each must be recovered; "nothing" on either side is a `mismatch`.
- Removal test (`BP-R3`) against the node's `prepares`: `mismatch` when the reader finds nothing lost.
- Hand-over (`TR-R1`) against the node's goal: both the preceding result and why the next unit needs it must be found.
- When two reads of the same text were run, compare them with each other as well as with the goal.

Routing of failures:

- A `mismatch` on purpose, point, gist or prediction goes to the planner of that unit; when only the writer may have missed the goal, the writer is tried once first.
- An emphasis failure goes to the writer under `N-C1`; a relation failure under `N-R1`; a meaning-at-first-use failure under `D-5`; a dispute under `D-9`.
- A `BP-R1` or `BP-R3` failure goes to the planner (function or placement); a `BP-R2` failure to the writer of the paragraph's opening or closing sentence under `BP-9` or `BP-12`; a `TR-R1` failure to the writer under `TR-6` or `TR-7`, then to the planner.
- In a revision run, a confusion about unchanged text is parked, not sent back.
