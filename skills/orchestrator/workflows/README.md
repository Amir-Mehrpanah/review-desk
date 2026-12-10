# Writing workflows

Control code for hierarchical writing: planner, writer, critic and blind-reader agents run over the plan tree,
each unit's goal data in its plan node's `goal.json`.
Not routed by the relay. The scripts hold control flow only and never hold rule text: each role agent's brief
carries the exact `relay.py resolve <descriptor>` command the script fixed, and the agent runs it and applies its output.

| script | unit it starts from |
|---|---|
| `write-document.js` | a document: parts, sections, subsections, paragraphs |
| `write-part.js` | a part or chapter: sections, subsections, paragraphs |
| `write-section.js` | a section: subsections, then paragraphs (a subsection: paragraphs) |
| `write-paragraph.js` | one paragraph, from its goal |
| `revise-paragraph.js` | existing paragraphs, one or several (no angle step) |

The five are generated from `src/engine/*.js` (one file per concern, joined in name order) by `node build.mjs`;
a script cannot import, and `workflow()` nests one level only, so each level script carries the whole engine.
Edit the files in `src/engine/`, then rebuild and run `node test/dry-run.mjs`.

One topic per file, in `docs/`:

- `docs/invoking.md`: Invoking a workflow
- `docs/store.md`: The store: goal data on the plan tree
- `docs/run.md`: How one run proceeds
- `docs/injection.md`: How rule text reaches an agent
- `docs/agent-io.md`: What an agent may carry: the rules for every step that has an agent run a command or copy text
- `docs/angles.md`: Pausing for angles and resuming
- `docs/budget.md`: Budget
- `docs/testing.md`: Testing
