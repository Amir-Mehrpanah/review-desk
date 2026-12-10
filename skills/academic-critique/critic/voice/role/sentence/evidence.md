# Voice: a sentence that supports a claim (observation, number, example, pointer to a float)

Base: papers A, C, D, E; sentence roles labelled by one reader. Observed result n = 23; equation-carrying step
n = 25; 72 of 724 sentences point to a figure or table.

- `V:evid-1` An observed result states the claim first and attaches its figure or table after it, in parentheses
  or at the end: a reference in 17 of 23 observations; a float as subject or first word in 0 of 72 float
  sentences; "As shown in [Fig]," opens 2 of 72. Flag a float as subject or opener.
- `V:evid-2` Observations are connective-led more often than not (14 of 23) and carry no citation (0 of 23).
  Flag an observation of the author's own result that cites someone else's work as its support.
- `V:evid-3` An equation-carrying step introduces the display inside the sentence and names the quantity first:
  "we" in 16 of 25, a colon before the display in 14 of 25, mean 23.5 words.
