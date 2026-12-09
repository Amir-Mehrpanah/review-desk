# Citation grounding records

Written by the `citation-grounding` skill, read by the review desk at publish time and live
(the server rereads it when it changes, the page polls every 4 s) to draw an icon at the top
right of each citation in the PDF and beside it in the editor.

File: `<project root>/cited_papers/grounding.json` (the project root: the first of the writing root, the LaTeX root's git top level and the LaTeX root that has one).
The papers themselves are `cited_papers/<bibkey>.pdf`, their extracted text
`cited_papers/text/<bibkey>.txt`.

```json
{
  "version": 1,
  "papers": {
    "lapuschkin_unmasking_2019": {
      "pdf": "cited_papers/lapuschkin_unmasking_2019.pdf",
      "source": "https://arxiv.org/pdf/1902.10178",
      "status": "downloaded"
    }
  },
  "citations": [
    {
      "id": "3f9a0c1d2e4b",
      "file": "chapters/introduction.tex",
      "line": 21,
      "anchor": "its content \\cite{lapuschkin_unmasking_2019}",
      "key": "lapuschkin_unmasking_2019",
      "claim": "Localizing a fault ... its content.",
      "claim_sha256": "…",
      "verdict": "grounded",
      "quote": "verbatim passage from the paper",
      "page": 3,
      "explanation": "The quote states that ... which is the claim.",
      "checked": "2026-11-29"
    }
  ]
}
```

| field | meaning |
|---|---|
| `papers[key].status` | `downloaded`, `missing` (no open copy found), `mismatch` (a PDF that is not the cited work; treated like `missing`), `manual` (placed by the user) |
| `papers[key].reason` | `missing`/`mismatch` only: `paywalled`, `no-open-copy-found`, `download-blocked`, `not-a-pdf`, `identity-mismatch`, `book`, `no-identifier` |
| `papers[key].tried` | each source fetch attempted, in order: `{"source": "doi: openalex", "detail": "10.1007/…", "outcome": "paywalled: publisher copy only, no open-access location"}`; on `missing`/`mismatch` (always) and `downloaded` (the trail to the copy kept) |
| `papers[key].candidate`, `candidate_bib` | a paper fetched for the add step whose key is not yet in the project bib: `true` and the absolute path of the bib holding its entry, which identifies it; dropped once the key is in the bib |
| `citations[].id` | sha256 of `file`, `key` and `claim`, first 12 hex characters |
| `file`, `line`, `anchor` | where the `\cite` is; `anchor` is verbatim source text containing it; the desk places the record by the exact rules under Placement, never at the stored `line` |
| `key` | one bib key; a `\cite{a,b}` gives one record per key |
| `claim` | the sentence (or clause) the citation supports, verbatim from the source |
| `claim_sha256` | of `claim`; when the sentence at the anchor no longer matches, the record is stale |
| `verdict` | `grounded` (the quote supports the claim), `partial` (supports part of it, or a weaker form), `ungrounded` (the paper does not support it), `unavailable` (no copy of the paper to check) |
| `accepted`, `assessed` | optional, together: the user marked the citation supported (`accept.py ID --by NAME`); `verdict` is then `grounded`, `assessed` keeps the check's verdict, `accepted` is `{"by", "date", "note"}`; kept by later runs while the claim is unchanged |
| `quote` | verbatim from `cited_papers/text/<key>.txt` (checked mechanically); empty for `ungrounded`/`unavailable` |
| `page` | page of the quote in the PDF, when known |
| `explanation` | one to three sentences: why this verdict, what is missing for `partial`; for `unavailable`, the paper's `reason`, what was tried and how to place the PDF |

Placement: an icon appears only on the exact `\cite` its record belongs to; when that cannot
be determined exactly, no icon is drawn. The desk does not read positions from this file and
never guesses (no nearest line, no similar text, no other `\cite`, no end of line). In a text,
a record's `\cite` is found by these rules, in order (`grounding.find_cite`); a live `\cite`
is one outside comments and verbatim-like environments:

1. The `anchor` occurs exactly once, each `\cite` in it read with any key list (otherwise
   verbatim), and exactly one live `\cite` starting inside it holds the `key`: that `\cite`.
   Stale only when the `claim`, its `\cite` key lists aside (whitespace runs match any
   whitespace), is no longer in its paragraph ("claim changed since the check"). A key removed
   from a `\cite{A,B}` thus leaves the other key's record placed and fresh.
2. Otherwise, exactly one live `\cite` in the file holds the `key`: that `\cite`, stale
   ("the sentence changed since the check"). This identifies the citation by its key.
3. Otherwise no position and no icon, stale. The reason names the text it is about, "the
   build's source" (the PDF's side) or "the file on disk" (the editor's side): "the citation
   is not in the build's source", "the key is cited N times in the build's source; the record
   cannot be placed", "the file is not among the build's sources", and on the editor's side
   "the citation is not in the file on disk", "the key is cited N times in the file on disk;
   the record cannot be placed", "the file is not on disk". The page shows the PDF side's
   reason as the server rewords it against the file on disk (`grounding.pdf_reason`): placed
   on disk but not in the build's source, "Not in the current PDF: it was built before this
   citation was added. Rebuild to place it." (or, when the build's source cites the key
   several times, "Not placed in the current PDF: it was built before the text on disk.
   Rebuild to place it."); in neither, "the citation is no longer in the file: neither in the
   build's source nor on disk".

Each side is placed in its own text by the same rules; lines are never mapped between them.
The editor: the file as it is on disk now (the text the editor shows); the server sends the
line and column after the `\cite` with the file's blob id, and the page draws the icon there
only while its copy is exactly that blob (no unsaved edits). While it is not (unsaved edits, or
saved and the new blob's places not yet polled) the icons drawn stay and move with the text,
each showing the state of its `\cite` in the edited text. The page decides none of this: about
100 ms after the last edit it posts the unsaved text to `POST /api/p/<project>/grounding/unsaved`
(`{"path", "text", "marks": [{"key", "key_index", "cite": [text when drawn, now], "claims":
[[text when drawn, now or null]]}]}`), and the server answers with the same functions it uses for
the file on disk (`grounding.unsaved`: `restate` per icon, `detect` for the text):
`{"marks": [{"state": null | "unchecked" | "placeholder", "key", "previous", "key_index"}], "cites": [{"line",
"from", "ch", "key_index", "key", "state"}]}`. Only a `\cite` deleted loses its icon at once (its
text is gone). The rules, compared with all whitespace removed:
the `\cite` deleted, no icon; its key still in the `\cite`'s key list (another key removed or
added), its key kept; else its key replaced (the key at `key_index` in the list, none if the
list is shorter) by a placeholder key, the placeholder icon, by another key, "not checked"; a
record whose claim, its `\cite` key lists aside, no longer reads as checked (none of the
server's `claim_spans`, the places of the claim in the paragraph that the stale check finds,
reads as it did), "not checked"; otherwise unchanged. Edits elsewhere
change no icon. On the lines an edit writes, every key of a live `\cite` of the skill's
commands (the server's `detect`, exact matches only) that has no icon
from the server's places (none on that exact `\cite` at that key index) gets a local one as
soon as the answer arrives, where the server will place it (after the `\cite`, at its key index): a placeholder key
the placeholder icon, another "not checked", with the save-first note in its popover; a local
icon whose `\cite` or key no longer reads so goes. After a save the page reloads the
placements at once; the local icons stay until the places for the saved blob arrive, then the
server's replace them at the same places. The PDF: the bundle's copy of the
sources (the PDF's own text). Each build marks every `\cite` in its copy of the sources
(`reviewdesk/citemarks.py`) and TeX records where the label ends (a zero-size PDF annotation,
exact under rotation and scaling); publish checks every mark against the PDF's word boxes,
and the record placed in that text gets `at` (page, x, y) from its `\cite`'s marks, where its
icon is drawn.

Icons: `grounded` green shield, `partial` yellow warning, `ungrounded` and `unavailable` red
danger. A stale record shows its icon greyed with its reason. Hovering
or focusing an icon opens a popover with the verdict, the claim, the quote (with page) and
the explanation.
