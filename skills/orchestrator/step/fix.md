# Fix: an error made by an agent, a workflow or a tool

Applies when the user reports an error the agents made, or an agent finds one, in code, config, a
workflow or produced text: before the fix is briefed, and again before it is reported fixed.

## Judgement (orchestrating model)

1. Cause: name what made the error possible (the code that wrote it, the interface that required
   it, the missing check), not the instance. The fix changes that, in the component that owns it,
   in whichever repo it lives. A boundary the user set on a component (generic tool, restart
   window) governs how it changes, never whether.
2. Layer: a guard goes in the lowest layer every writer passes through (the store, the file
   writer, the endpoint), not in the caller where the error showed. A new tool then inherits it.
3. Siblings: search every repo and skill for the same act (the written text, the function, the
   constraint) and fix each path, or list it in the report with the reason it stays.
4. Damage: what the error left behind (lines written, nodes made) is cleaned as its own item,
   apart from the fix.
5. No notes as fixes: a memory, a reminder in a brief, or a rule an agent must recall is not a
   fix. If the error could recur without the note, the fix is not done. A memory records a user
   preference, never "do not repeat this error".
6. Brief: a fix agent's brief names the cause (1), the layer (2) and the sibling search (3), and
   never fences off the component that owns the cause.
7. Accept: the fix is reported done only after a test tries the error through every path found
   in (3) and is refused or cannot occur.

## Workflow code

- The sibling search across the repos; the tests that try the error through each path.

## Report

The cause; where the guard now lives; the paths searched and what was done with each; the damage
cleaned; the tests run and their results.
