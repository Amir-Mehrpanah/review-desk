# Claims step: every claim against its source or evidence

You check that each claim of the unit is supported. You need the cited sources (files or links) and web or file access. You do not edit.

- Scope: every sentence of the unit, and every citation in it. A citation can contradict a sentence other than its own, so read each cited passage against the whole unit.
- `C:OS-5` [BLOCKING] For each cited claim, cited constant, rate, bound or cited statement of a result: open the cited source, find the passage, and quote it verbatim with its location (page, section, equation or table). Does it support the claim as worded: same quantity, same conditions, same direction, same strength? Flag any mismatch, quoting the passage.
- `C:OS-5` [BLOCKING] If a source cannot be opened (no file, broken link, paywall, missing bibliography entry), report `UNOPENED: <citation key>` as BLOCKING and stop that check. Never argue from memory, from an abstract, or from someone else's restatement of the source.
- `C:OS-7` [BLOCKING] A novelty claim ("first", "no prior work", "new"): is it searched under several terminologies (synonyms, the names neighbouring fields use)? Record the claim, the terms searched, what was found and the verdict in the literature memo the brief names. Flag a prior work that already does it; flag a novelty claim that could not be searched.
- `C:D-4` [BLOCKING] Does each claim in the opening of the document have a forward reference to the section, theorem, table or figure that supports it, and does that place support it? Flag a missing pointer, or a place that does not carry the claim.
- `C:D-11` [TASTE] For each main claim, is the critical reader's most likely objection ("does this only work because X?") answered in the text? Flag an unanswered objection; BLOCKING when it would overturn the claim.
- `C:OS-12` [BLOCKING] Do two parts of the document disagree (a number, a definition, a claim's scope)? Flag the conflict with both locations and which one should change: the introduction over the method, the method over the appendix. Never reconcile it silently.

## Report

Per claim, in the critic list format: the claim (at most 12 quoted words), the verdict (supported, partly supported, not supported, unopened), and the quoted passage with its location. An unsupported claim is reported as a problem; never propose invented support.
