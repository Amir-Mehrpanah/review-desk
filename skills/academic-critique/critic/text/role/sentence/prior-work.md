# Text critic: a prior-work sentence

Checks for written text. Default tag in brackets.

- `C:N-R8` [BLOCKING] Is the claim put in the mouth of whoever makes it? Flag an agentless "is claimed", "is believed", "is known" with no source. (Lipton)
- `C:N-B22` [BLOCKING] Is each citation a parenthesis, or are the authors named as the subject? Flag a bracketed citation used as a noun. (Steinhardt)
- `C:D-12` [BLOCKING] Is each borrowed method or idea cited at the point of use? Flag a missing citation. (Peyton Jones; Lipton)
- `C:OS-11` [TASTE] Does the sentence borrow a term from the cited paper that this text does not already use, or carry a detail with no role? Flag it. (user)
