# Routing contract (version 1)

A skill takes part by shipping `<skill-dir>/routing.json`:

```
{ "skill": "<name, equal to the directory name>",
  "contract": 1,
  "description": "<one line>",
  "dimensions": { "<dimension>": { "<value>": "<one-line definition>", ... }, ... },
  "always": ["<relative path>", ...],
  "routes": [ { "when": { "<dimension>": "<value>" | ["<value>", ...], ... },
                "files": ["<relative path>", ...] }, ... ],
  "max_lines": 40, "paired": "<optional sibling skill; check counts its routes' values as used>" }
```

## Matching

- A descriptor gives, for one skill, a set of one or more values per dimension it names
  (`dim=a`, `dim=a,b`, or `dim=a dim=b`). An unknown dimension or undeclared value is an error.
- A route matches when, for every dimension in its `when`, the descriptor has that dimension and
  the route's value (or any value in its list) is in the descriptor's set. A route whose `when`
  names a dimension the descriptor lacks does not match. An empty `when` always matches.
- Delivered: the `always` files, then the files of every matching route in table order,
  de-duplicated keeping the first occurrence.

## Files

- Every routed file is markdown, starts with a `# ` title line and has at most `max_lines` lines.
- Paths are relative to the skill directory, use `/`, end in `.md`, and never contain `..`.
- `SKILL.md` has at most 40 lines; it says what the skill is and how to get its content through
  the relay, and holds none of the content. Names match `[A-Za-z0-9][A-Za-z0-9_.-]*`.

## Conventions

- One file per dimension value; the relay composes one from each dimension. Never one file per
  combination of values, and no catch-all files: what every task needs goes in `always`, short.
- Each file stands alone and does not tell the reader to open other files.
- A definition says when its value applies, for a classifier that sees nothing else.
- Every `.md` in a folder that holds routed files is reachable by a route or `always`.
- After any change: `python3 ~/.claude/skills/relay/scripts/relay.py check <skill> --strict`.
