# The hitl file (JSON)

`human_in_the_loop.json`: the user's open action points, written by Claude, read by the
review desk at publish time. Items are listed in PDF page order; the list shows the first
ten unsettled ones.

```json
{
  "notes": ["Branch trial-20 ...", "Rebuild with scripts/compile.sh ..."],
  "sections": [
    {
      "title": "Section 1.2.3, Data Modalities and the Focus on Vision (new, not approved)",
      "notes": ["optional notes of the section"],
      "items": [
        {
          "id": "c1-modalities-p1",
          "kind": "review",
          "text": "Paragraph 1, the modalities XAI has been studied on.",
          "notes": ["optional, one string per note"],
          "where": [
            {"file": "chapters/introduction.tex", "lines": [99, 109],
             "anchor": "Explainability methods have been studied", "page": 35}
          ],
          "base": "49d1379^",
          "options": ["keep", "cut \"vision\" there"],
          "recommended": "keep"
        }
      ]
    }
  ]
}
```

| field | required | meaning |
|---|---|---|
| `id` | yes | stable, unique slug (letters, digits, `. _ : -`, at most 40 characters); verdicts and comments attach to it |
| `kind` | yes | `review`, `decide`, `approve`, `check` or `mark` |
| `text` | yes | the action point, one or two sentences |
| `where` | no | places in the source; `file` relative to the project's source root |
| `where[].lines` | no | `[first, last]` line in the file at the time of writing |
| `where[].anchor` | no | the first words of the passage, verbatim; placed at publish where it occurs exactly once in the file (keeping the length of `lines`); otherwise the place shows "anchor lost" and its `lines` are not used |
| `where[].page` | no | physical PDF page, used when SyncTeX has no position |
| `base` | no | git revision the passage's change is shown against (diff gutter); default `HEAD` |
| `options`, `recommended` | no | for `decide` items |
| `notes` | no | extra lines shown in the detail panel |

Paths are relative to the project's source root (its `latex_root`, for the example paper `examples/paper/`).

## Verdicts

The detail panel of an item has **Approve** and **Revise**. Revise opens a text box for the
feedback. A verdict is stored as a message on the item's thread (`verdict: "approve"` or
`"revise"`, the feedback as text), queued for Claude like an `@claude` message
(`review-desk queue list`), and the item leaves the top-ten list. Claude acts on it, deletes
the item from the file (approve) or rewrites it (revise), and answers the thread.
