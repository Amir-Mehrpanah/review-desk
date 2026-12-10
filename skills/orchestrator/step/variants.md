# Variants: comparing two versions

When the user asks to compare two versions of a unit, or two versions are on the table, the
comparison is made from a tool, never from memory.

## Rules

1. The difference between the versions is produced by a tool (a word-level diff), not recalled or
   retyped.
2. Any counts given for the versions (length, number of changed parts) are measured, not estimated.
3. The comparison says what each version commits to and what each concedes, in a line or two each.
4. The orchestrator does not merge the versions or pick one unless the user asks; when asked for a
   recommendation, it gives one with its reason and leaves the choice to the user.

## Workflow code

- Producing the diff and the counts, and attaching them to the comparison.

## Judgement (orchestrating model)

- What each version commits to and concedes, and any recommendation the user asked for.
