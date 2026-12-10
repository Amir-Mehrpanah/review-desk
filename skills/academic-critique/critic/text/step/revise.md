# Text critic: a revision of existing text

Checks for written text. Default tag in brackets. The brief lists the user-written sentences, the user's decisions, the changed sentences and the ledger.

- `C:OS-20` [BLOCKING] Did only the criticised parts change, with every other sentence verbatim? Flag any unrequested change. (user)
- `C:OS-21` [BLOCKING] Is the user's wording kept except for grammar, the user's key terms verbatim, and no token the user removed re-added? Flag any breach. (user)
- `C:OS-22` [BLOCKING] Is the replacement no longer than the original unless growth was asked for, with counts reported as orig → new? Flag growth. (user)
- `C:OS-23` [BLOCKING] Was vagueness fixed by adding mechanism the goal does not need? Flag it; the claim should be cut instead. (user)
- `C:OS-24` [BLOCKING] Were comments addressed to the writer resolved and deleted, other comments kept, nothing commented out, placeholder citations kept? Flag any breach. (user)
- `C:OS-25` [BLOCKING] Was only the unit in scope edited? Flag an edit to a neighbour; a problem there is a note, not an edit. (user)
- `C:OS-26` [BLOCKING] Round 2 and later: judge only the changed sentences and whether each applied item is resolved. Do not raise anything already in the ledger unless the latest change brought it back. (user)
- `C:OS-27` [BLOCKING] Raise an item that undoes a user decision, or suggest anything that lengthens the text. (user)
