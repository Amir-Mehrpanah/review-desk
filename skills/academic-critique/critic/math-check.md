# Math step: what to verify and how to report it

You verify the mathematics of the unit. How to verify, and the status label each result gets, come with the verification rules delivered alongside this file; this file says what is in scope and how to report.

## Scope (`C:OS-66`)

- Every identity, equality, inequality, factor and constant in the unit, symbolically wherever it is symbolic.
- Every cited constant, rate, bound or statement: checked against the cited text itself, with the supporting passage quoted and located. If a cited source cannot be opened, stop that check and report it as BLOCKING; never substitute memory or a restatement.
- Each quantitative claim of the prose: does it follow from what the text states or cites?
- Every `MATH:` doubt handed over by another critic step, listed in the brief.
- Round 2 and later: only the changed sentences, and nothing already in the ledger unless the latest change brought it back.

## Discipline (`C:OS-74`)

- One claim per check. Fix the statement (objects, quantifiers, hypotheses) before checking any proof of it.
- Toy-data and numeric experiments stay in the scratchpad. Their numbers never enter the text or a suggested fix.
- Do not edit the prose and do not judge its style.

## Report

A numbered list in the critic format, each item tagged BLOCKING (an error, a cited constant that does not match its source, a claim that does not follow, an unopenable source) or TASTE (a step left unexplained that is correct), with its evidence: the tool output, or the quoted passage with its location. If nothing is wrong, one line saying so.
