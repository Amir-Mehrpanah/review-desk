# Goal data of a plan node (format v1)

There is one tree, the plan tree. A plan node `<plan dir>/<id>.md` may have its
writing-loop goal data in the file `<plan dir>/<id>.goal.json` next to it (the same
id). Nothing else stores goal data; `writing/<doc>/tree.json` is retired and the desk
never reads it, nor `% wf:` lines. The link between a paragraph and its node is only
the node's marker line `% plan: <id>` above the paragraph (`review-desk plan add-node`
writes both, as the desk's **Add node** does).

```
{
  "version": 1,
  "node": "<plan node id, equal to the file name>",
  "context": {...} | null,          document-level context, only on the node the loop
                                    treats as the document root (e.g. the chapter node)
  "goal": {                         the unit's own fields; absent keys are left out, never null
    "unit", "role", "shape", "goal", "goal_source", "takeaway", "status",
    "function", "builds_on", "prepares", "narrative", "genre", "math", "angle",
    "requests": [str]
  },
  "rounds": [ {"round", "kind", "base", "feedback",
               "angles": [ {"id", "round", "label", "axis", "summary", "foregrounds",
                            "gives_up", "rank", "serves_takeaway", "variant_of",
                            "change_applied", "desk_id"} ]} ],
  "sentences": [ {"id", "position", "goal", "takeaway", "status", ...the goal fields} ],
  "ledger": [ ... ],                the unit's ledger entries
  "revisions": [ ... ],             revision records of this unit
  "migrated_from": "writing/<doc>/tree.json#<old node id>" | null
}
```

- `goal.status` is the writing-loop status (`goal-set`, `angles-proposed`,
  `variants-requested`, `angle-chosen`, `plan-checked`, `decomposed`, `scaffolded`,
  `written`, `done`, `cap`, `replan`, `scaffold-failed`, `critic-failed`,
  `check-failed`); the plan node's own `status:` front matter stays its plan status.
  Neither overwrites the other.
- Writes are atomic (a temporary file in the plan dir, then a rename) under the
  per-file lock `<plan dir>/.<id>.goal.json.lock` (`flock`, exclusive). The desk
  writes `goal.status` (the status chip in the node's detail panel), and from the
  node's Goal tab `goal.goal` (with `goal_source: user`), and
  `goal.angle` when an angle is chosen: `{"chosen": <angle id>}` for Claude's
  unedited proposal of an angle in `rounds` (its `ref`), else `{"chosen": "user",
  "text"}`, with `chosen_by`. A choice moves a status before it (none, `goal-set`,
  `angles-proposed`, `variants-requested`) to `angle-chosen` when there is a goal;
  a goal set with no status gives `goal-set` (`angle-chosen` with an angle). A
  missing file is made in format v1.

## What the desk does with it

`publish` (and every plan reread) puts each node's goal data on its node in the
bundle's `plan.json` as `goal`: `{"context", "goal", "rounds", "sentences",
"migrated_from"}` with only the fields above (the ledger and the revisions are left
out), `null` for a node without a goal file, and `{"error"}` for a file that is not
JSON, not version 1, or names another node (the node shows it; nothing is guessed).

The node's detail panel shows the goal, takeaway, links, sentence goals and
the context, and the angles: the angles posted to the desk for the unit
`plan:<id>` (`review-desk angles add PROJECT plan:<id> "statement" --round R --rank K
--ref <angle id>`) are matched to the goal data's angles by `ref` (or `desk_id`), the
current round first, ranked, earlier rounds folded. A reviewer chooses or edits an
angle there, or asks for variants by a comment on the node; the loop reads both back
with `review-desk angles status PROJECT plan:<id> --json`.

`review-desk plan goal PROJECT ID` prints the path of a node's goal file.

The Goal tab under the node's comments edits the goal and shows the angles (choose
one; an angle of one's own is written in the node's comment box and posted with **Add
as angle**, `angles/plan:<id>/propose`), asks Claude for angles (a Claude chat on the node,
`loop: angles`) and, with a goal and the node's marker above a paragraph, **Write
paragraph** (a Claude chat, `loop: write`, whose request names the write-paragraph
script and its args from the project's `writing` config). Such chats are no feedback on
the angles: `angles status` leaves them out.
