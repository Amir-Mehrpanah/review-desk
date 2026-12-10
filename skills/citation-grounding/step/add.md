# Step add: insert a grounded citation for a claim

The user points at a sentence that needs a citation (a request, or a review-desk comment such
as "@claude put a citation here with grounding from the citation by quoting ...").

1. Fix the claim: the sentence at the place the user marked, verbatim. If the user named a
   paper or a part to quote, use it as the first candidate.
2. Candidates: a finder agent proposes up to three (bib first, then search) into a JSON file.
3. For a candidate with a new bib entry: write the entry alone to `<run>/<key>.bib` and run
   `fetch.py <key> --candidate-bib <run>/<key>.bib` (never `--bib`, which replaces the project
   bib). The paper is stored as a candidate and check.py identifies it against that file, so
   keep it. The identity check against page 1 (title words, an author surname, the year when one is shown) is
   what verifies the entry; a `mismatch` or `missing` candidate is dropped or reported for the
   user to place by hand.
4. Ground the claim against each fetched candidate with a fresh grounding agent, using the
   claim text as given (no collected id yet): it returns the quote and verdict, and
   `verify.py --quote <key> "<quote>"` must pass (add `--candidate-bib <run>/<key>.bib` for a new key).
5. Insert for `grounded` (or `partial` when the user accepts the narrower claim), and always
   for a key the user chose in the reply, whatever its verdict or check result: add the bib
   entry if new, add `\cite{key}` (replacing a `todo` key at that place) before the sentence's
   final punctuation, no other change to the sentence.
6. Then run collect on those lines, write the agent's result to `results/<id>.json` under the
   new id, and run verify, record and check as usual. A record is stored only when verify
   passes; a failure is reported in the reply, never repaired in this run (skill files are
   read-only to a desk session).
7. Reply (in the review desk, on the comment's thread) with the key, the quote with its page,
   the verdict, and any check failure. Leave the change uncommitted.
