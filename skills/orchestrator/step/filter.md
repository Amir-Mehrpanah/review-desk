# Filter: which returned items survive

Every item a role returns is filtered before it goes anywhere: to the writer, to the report or to
the user. Filtering is judgement; it is never delegated to the role that raised the item.

## Drop an item when

1. It is already in the ledger, unless the latest diff brought the problem back.
2. It is tagged TASTE. A TASTE item never goes back to the writer; at most it is listed in the
   report.
3. It undoes a decision the user made or wording the user wrote, punctuation included.
4. It re-asks a decision the user settled, however the role phrases it, even as something new.

## Otherwise

- A BLOCKING item that survives goes to the writer in the next round.
- An item that only the user can settle (it touches the user's own wording or a real decision of
  the user's) is marked for-user.
- An item outside the unit's boundaries is parked for the unit it concerns; it is not fixed in
  place.

## Recording

Every item, dropped or kept, gets an outcome in the ledger, with the reason for a drop. Dropping is
silent toward the roles and the user, never toward the ledger.

## Workflow code

- Matching new items against the ledger by identifier and location, and passing only the survivors
  on; collecting the outcomes.

## Judgement (orchestrating model)

- Whether an item undoes or re-asks a user decision, whether a diff brought a problem back, and
  whether an item is for the user.
