# Text critic: subject, verb and parsing

Checks for written text. Default tag in brackets.

- `C:N-O4` [TASTE] Does the main verb arrive early, without a long introductory phrase before the subject? Flag a long run-up. (Williams)
- `C:N-B1` [TASTE] Are more than a few words placed between subject and verb? Flag the interruption. (Gopen-Swan; Duke)
- `C:N-B2` [TASTE] Is the action in the verb, not in a noun with an empty carrier verb ("is", "has", "was performed")? Flag the empty verb. (Gopen-Swan; Williams)
- `C:N-B3` [TASTE] Does the subject answer "what is this sentence about?" Flag a subject that is not the character; for the authors' own work the character is "we" (`C:N-B8`). (Williams; Duke)
- `C:N-B4` [TASTE] Is the subject a long phrase that itself contains actions or definitions? Flag it for a split. (Williams; Duke)
- `C:N-B5` [TASTE] Is each action-noun a back-reference to a verb already stated? Flag a new action hidden in a noun. (Duke)
- `C:N-B6` [BLOCKING] Is each passive justified by information order or an unimportant agent, and can the reader tell who did every action? Flag a hidden agent. (Gopen-Swan; Lipton)
- `C:N-B7` [BLOCKING] Does any model, method or dataset "try", "want", "think" or "understand"? Flag it. (Lipton; Lipton-Steinhardt)
- `C:N-B8` [BLOCKING] Is "we" the subject of every sentence about the authors' own work, with their paper named only as where the work is? Flag an included paper, or a group of them, as the subject of a verb (`unit_check.py --genre kappa|thesis` lists each). Is "we" otherwise used consistently and opinion marked? Flag a switch. (Knuth; Lipton; user)
- `C:N-B9` [BLOCKING] Can a first-time reader misparse the sentence at any point? Flag the garden path. (Knuth)
- `C:N-B10` [BLOCKING] Is "that" present after "assume", "suppose", "show" when a clause follows? Flag its absence. (Knuth)
- `C:N-B11` [BLOCKING] Does each "this", "that", "these", "it" have one nearby unambiguous referent? Flag an ambiguous referent; prefer "this + noun". (Widom)
- `C:N-B18` [TASTE] Can a negative formulation be restated affirmatively? Flag it. (Williams; Lipton)
- `C:N-B19` [TASTE] Is a subordinate clause hung on a subordinate clause, or does the sentence do two unrelated jobs? Flag it for a split. Length alone is not a fault. (Williams; Steinhardt)
