# Step collect: list the citations in scope

`python3 $S/collect.py <scope>... --out <run>/collected.json`, a scope being a .tex path
relative to the LaTeX root, optionally with lines: `chapters/introduction.tex:20-45`.

- It parses `\cite`, `\citep`, `\citet`, `\citealp`, `\citealt`, `\parencite`, `\textcite`,
  `\autocite`, `\footcite`, with optional `[...]` arguments and several keys; commented text
  (after an unescaped `%`) is skipped.
- Per (cite, key): `id`, `file`, `line`, `anchor` (verbatim source around the cite, unique in
  the file), `key`, `claim` (the sentence holding the cite, verbatim LaTeX, whitespace runs
  collapsed), `claim_sha256`.
- A `\cite`'s key list never counts: `id` and `claim_sha256` are computed from the claim with
  every key list emptied (`\citep[p.~3]{}`), and an anchor is unique, and found, with each
  `\cite` in it matching the same command and options with any key list. Anchor and claim are
  stored as written. Removing `b` from `\cite{a,b}` leaves the record of `a` current.
- `placeholders`: `todo...`/`TODO...` keys, reported to the user as citations still to find.
- `unknown_keys`: cited keys missing from the bib; report them; they cannot be grounded.
- The claim is the whole sentence. When a sentence carries several cites, each supports the
  clause it is attached to; the grounding step judges that clause.
