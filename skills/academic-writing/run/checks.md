# Writing run: domain checks

The checks a writing run adds to the generic checks before the report. Each is run by a tool on the changed LaTeX, never judged by eye.

- `O:OS-65` Before reporting, check that: the diff touches only the units in scope; every citation key in the changed text exists in the bibliography; the change adds no new comment, deletes no comment and leaves no text commented out; placeholder citations the user left are still there; nothing is committed.

A missing citation key, a deleted comment or a commented-out passage goes back to the writer as a BLOCKING item (restore a deleted comment verbatim). A citation key that cannot be found in any bibliography file is reported to the user, never invented.
