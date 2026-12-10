# Text critic: prose around formulas

Checks for written text. Default tag in brackets.

- `C:M-1` [TASTE] Do two formulas ever touch with only punctuation between them? Flag it; separate them by words. (Knuth)
- `C:M-2` [TASTE] Does the running text use logical symbols as abbreviations? Flag them; write words. (Knuth)
- `C:M-3` [BLOCKING] Read the passage with each formula replaced by "blah": is it still connected, complete sentences? Flag a broken one. (Knuth; Dunleavy)
- `C:M-4` [BLOCKING] Does each step say why it is taken or what it yields (the current goal, sub-goal and strategy)? Flag bare chains of formulas. (Knuth; Steinhardt)
- `C:M-5` [BLOCKING] Is the sentence before a theorem, algorithm or display complete or ending in a colon, with no colon before a display that is the object of the verb? Flag it. (Knuth)
- `C:M-9` [TASTE] Are trivial and degenerate cases addressed where a statement is first made? Flag an unaddressed case. (Halmos)
- `C:M-10` [BLOCKING] Does any symbol change meaning, any object change symbol, or any index letter change range? Flag it. (Knuth)
- `C:M-11` [TASTE] Could the content be said in words or with fewer indices, with no subscripted subscripts and no name for an element never referred to? Flag surplus notation. (Halmos; Knuth)
- `C:M-12` [TASTE] Are important formulas displayed, those referred to from afar numbered, and long inline formulas displayed? Flag it. (Knuth; Steinhardt)
- `C:M-16` [TASTE] Are small numbers used as adjectives spelled out and named references capitalised ("two passes", "Theorem 1")? Flag it. (Knuth)
- `C:N-O6` [BLOCKING] Does any sentence start with a symbol? Flag it. (Knuth)

A doubt about whether a formula is correct is marked "MATH:" and passed on; this step does not settle it.
