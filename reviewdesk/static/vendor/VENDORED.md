# Vendored libraries

Both were downloaded on 2026-11-27 from the npm registry (the projects' own
release channel), checked against the registry's sha512 integrity value, and
copied here unmodified. Nothing is fetched at run time.

| library | version | source | sha512 (npm integrity) | licence |
| --- | --- | --- | --- | --- |
| CodeMirror 5 | 5.65.18 | https://registry.npmjs.org/codemirror/-/codemirror-5.65.18.tgz | `Gaz4gHnkbHMGgahNt3CA5HBk5lLQBqmD/pBgeB4kQU6OedZmqMBjlRF0LSrp2tJ4wlLNPm2FfaUd1pDy0mdlpA==` | MIT |
| PDF.js (pdfjs-dist) | 3.11.174 | https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-3.11.174.tgz | `TdTZPf1trZ8/UFu5Cx/GXB7GZM30LT+wWUNfsi6Bq8ePLnb+woNKtDymI2mxZYBpMbonNFqKmiz684DIfnd8dA==` | Apache-2.0 |

Files taken:

- `codemirror/`: `lib/codemirror.js`, `lib/codemirror.css`, `mode/stex/stex.js`,
  `addon/search/{searchcursor,search,jump-to-line}.js`, `addon/dialog/dialog.{js,css}`,
  `addon/selection/active-line.js`, `LICENSE`.
  Added 2026-12-09 from the same tarball (integrity value checked again):
  `addon/comment/comment.js` and `keymap/sublime.js`. Only the commands
  `toggleComment`, `swapLineUp` and `swapLineDown` are bound; the sublime
  keymap itself is never enabled.
- `pdfjs/`: `build/pdf.min.js`, `build/pdf.worker.min.js`, `cmaps/`, `standard_fonts/`, `LICENSE`;
  and (added 2026-11-28, same tarball and integrity value) the viewer components
  `web/pdf_viewer.js`, `web/pdf_viewer.css` and `web/images/` (icons the CSS and
  the annotation layer refer to).

CodeMirror 5 and this PDF.js build are plain scripts: no bundler and no Node
are needed to serve them.
