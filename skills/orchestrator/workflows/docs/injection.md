# How rule text reaches an agent

1. Code builds the descriptor from the node and its ancestors (`actor`, `step`, `unit`, `position`,
   `parent_position` and `part_role` read off the plan tree, roles, `shape`, `genre`, `math`; the blind reader gets `actor`, `step`, `unit` only).
2. A haiku agent runs `relay.py resolve <request> --files-only --format json` and returns only the manifest numbers
   (file count, lines, hash) through its schema; no rule text passes through it. Equal requests within a run are
   resolved once. The hash goes into the unit's ledger.
3. The role agent's brief carries the exact command `python3 $HOME/.claude/skills/relay/scripts/relay.py resolve <request>`
   with the instruction to run it first, as written, and apply its output as the rules for the task. The agent
   chooses no descriptor, runs no other relay command and opens no skill file. The script never holds rule text.
4. The role agent returns the hash of the manifest line it got as `relay_hash`, a field the engine adds to every
   role schema (`role`, `03-relay.js`). The brief does not contain the hash, so only an agent that ran the command
   can return it. A hash that differs from the manifest agent's halts the run: no agent is called after it, no save
   is sent, and the run ends with the defect; nothing is retried.
A role or shape neither recorded nor given (a new root, a paragraph to revise) is classified first, by one haiku agent under
the relay's output schema. How results may pass through an agent: `agent-io.md` in this folder.
