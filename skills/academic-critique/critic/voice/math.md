# Voice: equations and formal results in prose

Base: papers A, C, D, E; 29 sentences that carry a display equation; 9 formal results (theorem, proposition,
lemma, corollary), 11 remarks, 4 definition bodies. n under 25 except the equations: an indication.

## Display equations

- `V:eq-1` A display is introduced inside a sentence that names the quantity first. Lead-ins of 29: "defined as",
  "given by", "written as" 9; a noun phrase or clause and a colon 7; "as follows" 6; running straight in after a
  verb or comma 4; the display opening the sentence 3 (all in A). Flag a display with no lead-in that names it.
- `V:eq-2` A colon directly before the display is normal: 16 of 29.
- `V:eq-3` New symbols are glossed in the same sentence (", where ...", 11 of 29) or the next (4 of 29). Flag a
  symbol used two sentences after its display with no gloss.
- `V:eq-4` No paragraph ends on a bare equation (1 of 29); no new sentence starts with a capitalised "Where"
  after a display (2 of 29, both in the oldest paper, read as slips). Flag either.
- `V:eq-5` A sentence that reads the equation may follow ("This shows that ..."): 4 of 29 next sentences, and 2
  continue the same sentence (", which ...", ", highlighting ...").

## Formal results

- `V:thm-1` A formal result is announced in plain words first ("In the following proposition, we show ..."):
  7 of 9; the two others follow directly on another formal statement.
- `V:thm-2` The proof location stands beside the statement, in the announcing sentence or the one right after:
  7 of 9.
- `V:thm-3` A plain-words reading follows at once ("Intuitively", "In simple terms", or the result's name and a
  verb such as "suggests" or "establishes"): 9 of 9. Flag a formal result with no reading after it.
- `V:thm-4` Statement shape: one claim sentence (4 of 9), or "Let ..." setup sentences then one claim (3 of 9).
  Impersonal: "we" in 6 of 55 sentences inside theorem-like bodies (11%) against 39% overall.
- `V:thm-5` A remark carries interpretation and consequence, not housekeeping: its first sentence is an
  interpretation in 9 of 11.
