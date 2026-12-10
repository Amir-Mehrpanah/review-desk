# Ledger: the record of every item

Each unit has one ledger. It holds every item raised for the unit, by any role, in any round, with
its outcome. Nothing raised disappears from it.

## Outcomes

- applied: sent to the writer; later marked resolved or unresolved by the next critic round.
- dropped: filtered out, with the reason in a few words.
- parked: belongs to another unit or another part of the work; kept as a note for it.
- for-user: only the user can settle it; it goes into the report as a question.

## Other entries

- The round number in which each item was raised and in which it was settled.
- The number of writer rounds used.
- For every brief sent: the role, the round and the relay manifest line of the text it received.

## Use

- From round 2, critics and the math check receive the ledger and do not raise an item already in
  it, unless the latest diff brought the problem back.
- The writer receives the applied and dropped items as settled, not to be undone or revisited.
- The convergence test reads the ledger.

## Workflow code

- Storage as one JSON file per unit, appending entries, counting rounds, and reading the ledger for
  the convergence test.

## Judgement (orchestrating model)

- The outcome and reason given to each item.
