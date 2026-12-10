# Text critic: a formal statement

Checks for written text. Default tag in brackets.

- `C:M-6` [BLOCKING] Can the statement be understood if quoted alone, with standing assumptions named in it ("Under Assumptions 1 to 3")? Flag a statement that depends on unnamed context. (Knuth)
- `C:M-7` [TASTE] Is the statement one implication or declaration, one sentence if possible, free of proof remarks? Flag remarks inside it, and many hypotheses that signal a concept to isolate and name. (Halmos)
- `C:M-8` [BLOCKING] Is every hypothesis used, and every symbol in the statement used at least twice? Flag an irrelevant assumption or a one-use symbol. (Halmos)
