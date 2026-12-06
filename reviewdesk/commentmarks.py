"""Exact comment and word positions from the build (no estimate from the PDF's text).

Before TeX runs, `instrument` rewrites the build directory's copy of the .tex
sources (never the project, never the bundle's sources) with zero-width marks:

- comment marks: at the END of each source comment's text it puts `\\rdpm{N}`, as
  citemarks.py does after each \\cite (N: citemarks.mark_key of its file and its place
  among the file's comment marks). When the mark is typeset it leaves a
  zero-size, borderless PDF link annotation named `rdpm-K` at the point where the
  comment's text ends, on its baseline (the engine writes its /Rect in page
  coordinates after every transformation), and a line `N K page ht dp` in
  `<job>.rdpin`, written at shipout (`ht`, `dp`: the strut of the font there, so
  the page can centre the comment icon on the typeset line);
- word marks: at every safe word start and, where safe, at that word's end it
  puts `\\rdw{B}` (B = citemarks.mark_key of its file and 2 * word + 0 for the start,
  + 1 for the end, `word` the word's place among the file's marked words), which
  saves its position (\\pdfsavepos) and writes `B x y page ht dp` (x, y in sp) to
  `<job>.rdword` at shipout. A selection in the PDF is mapped to the source by
  which word marks it holds (`select`).

A mark goes in only where it is exact and changes nothing typeset: in prose,
which is an allow-list: paragraphs of the document body, the text of the items
of itemize, enumerate and description, and headings (PROSE_ENVS; never in any
other environment, such as tabular, array, a float, a theorem or a quote, nor in
a footnote or a caption, nor in a file \\input where the text is not prose:
`excluded_files`); a start at a word's start (after a space or a line end,
or right after the `{` of a text command such as \\emph{ or of a heading's
title that starts a word), or right before a \\cite, but never at the first
token of an item's text or of a paragraph in a list, which microtype's
\\leftprotrusion reads to set its letter into the margin; an end right
after a typeset character (or a text command's closing brace, a \\cite) where
the word may end (`end_follows`, the one rule for every end mark, linemarks.py's
too): right before a space, a line end, a `~`, closing punctuation, a \\label,
a % comment after which the word cannot go on, or a closing brace (the brace
that closes a heading's, caption's or footnote's text: just inside it; a text
command's or a group's: after it, or just inside it before `.` or `,`, as
`\\emph{x}.`, so no italic correction changes; never right after a font text
command's brace otherwise, as in `\\emph{x} y`: its italic correction kern
would be followed by the mark, which changes the line; never right after
display math, where TeX drops the next space). Never in math, verbatim, a % comment, a command name, an
argument that is not typeset text (keys, labels, environment names, optional
arguments), never where it would become a command's argument, never after a
control word (it would keep the space TeX drops there). A mark in a title is
typeset where the title is; written to the contents, a running head or a PDF
bookmark it expands to nothing. Anywhere else there is no mark (a
comment keeps its line-level pin); a mark is never moved to a place nearby. In
vertical mode a start mark starts the paragraph (\\leavevmode), as the
character after it would, so the paragraph and its lines are the same.

`read` joins the comment marks into

    {"version": 1, "marks": {thread id: {"page", "x", "y", "up", "down", "file", "base", "start", "end"}},
     "skipped": [{"id", "file", "line", "reason"}]}

`page` 1-based physical, `x`, `y` in PDF points from the page's bottom left (the
end of the text, on its baseline), `up`, `down` the line's extent above and
below the baseline in points; `base` the blob id of the text the build
compiled, `start`, `end` the comment's range in it: the page uses a mark only
for a comment whose anchor is still that range of that text.

`read_words` joins the word marks into

    {"version": 1, "files": [{"file", "base"}], "words": [[file index, start, end]],
     "marks": [[B, page, x, y, up, down]]}

`words[i]` the source span of word i (`word_end`), `marks` in the order TeX
shipped them out (reading order), a word typeset other than once left out.
"""
import gzip
import json
import os
import re

from . import anchor as anchor_mod
from . import scancache
from .citemarks import (CITE, DOCUMENTCLASS, KEY_STRIDE, LABELLED, _code_end, _markable, annotations, file_numbers,
                        mark_key, pdf_words)

MACRO_FILE = "rdpins.tex"
MACROS = r"""% review desk: exact comment and word positions (reviewdesk/commentmarks.py); build copy only
\csname newwrite\endcsname\rdpin@out
\csname newcount\endcsname\rdpin@n
\csname newwrite\endcsname\rdw@out
\ifdefined\pdfannot
  \def\rdpin@annot{\pdfannot width 0pt height 0pt depth 0pt}
\else\ifdefined\pdfextension
  \def\rdpin@annot{\pdfextension annot width 0pt height 0pt depth 0pt}
\else
  \def\rdpin@annot#1{\special{pdf:ann width 0pt height 0pt depth 0pt <<#1>>}}
\fi\fi
\ifdefined\pdfsavepos
  \let\rdw@save\pdfsavepos \def\rdw@pos{\the\pdflastxpos\space\the\pdflastypos}
\else
  \let\rdw@save\savepos \def\rdw@pos{\the\lastxpos\space\the\lastypos}
\fi
\AtBeginDocument{\immediate\openout\rdpin@out=\jobname.rdpin\relax
  \immediate\openout\rdw@out=\jobname.rdword\relax
  \ifdefined\pdfstringdefDisableCommands\pdfstringdefDisableCommands{\let\rdpm\@gobble\let\rdw\@gobble}\fi}
% typeset: the mark; written (the contents, a running head) or expanded: nothing
\def\rdpm{\ifx\protect\@typeset@protect\expandafter\rdpm@do\else\expandafter\@gobble\fi}
\def\rdw{\ifx\protect\@typeset@protect\expandafter\rdw@do\else\expandafter\@gobble\fi}
\protected\def\rdpm@do#1{\ifx\@onlypreamble\@notprerr\ifmmode\else\leavevmode\global\advance\rdpin@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdpin@annot{/Subtype/Link/Border[0 0 0]/NM(rdpm-\the\rdpin@n)}%
    \write\rdpin@out{#1 \the\rdpin@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter
      \space\the\ht\strutbox\space\the\dp\strutbox}}\x\fi\fi}
\protected\def\rdw@do#1{\ifx\@onlypreamble\@notprerr\ifmmode\else\leavevmode\rdw@save
  \begingroup\edef\x{\endgroup
    \write\rdw@out{#1 \noexpand\rdw@pos\space\noexpand\the\noexpand\ReadonlyShipoutCounter
      \space\the\ht\strutbox\space\the\dp\strutbox}}\x\fi\fi}
"""

# LaTeX's font text commands: each may end in an italic correction (\check@icr)
FONT_COMMANDS = frozenset(["emph", "textbf", "textit", "textsl", "textsc", "textup", "textmd", "textrm", "textsf",
                           "texttt", "textnormal"])
# the first argument is typeset text where it stands
TEXT_COMMANDS = FONT_COMMANDS | frozenset(["underline", "mbox", "footnote"])
# their (last) argument is a title typeset where the command stands; written to the contents,
# a running head or a bookmark, a mark in it expands to nothing (MACROS)
TITLES = frozenset(["part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph",
                    "caption", "addchap", "addsec", "minisec"])
# their text is typeset only elsewhere (the title page, the contents, running heads)
MOVING = frozenset(["title", "author", "date", "thanks", "addcontentsline", "markboth", "markright"])
# commands that typeset inline: a mark right after one (all its arguments read) is in the paragraph
INLINE = TEXT_COMMANDS | LABELLED | frozenset(
    "ref eqref pageref autoref cref Cref nameref url href textcolor colorbox textsuperscript textsubscript".split())
# the number of mandatory arguments of commands after which text may follow (a mark there
# cannot become their argument); a command not listed: its arguments are not known
ARITY = dict({name: 0 for name in (
    "noindent indent par item centering raggedright raggedleft em bf it sl sc rm sf tt bfseries itshape "
    "slshape scshape upshape mdseries rmfamily sffamily ttfamily normalfont tiny scriptsize footnotesize "
    "small normalsize large Large LARGE huge Huge smallskip medskip bigskip newline linebreak nolinebreak "
    "pagebreak nopagebreak newpage clearpage cleardoublepage maketitle ldots dots textellipsis LaTeX TeX today "
    "appendix frontmatter mainmatter backmatter tableofcontents listoffigures listoftables hfill vfill "
    "quad qquad null relax ignorespaces leavevmode protect footnotemark hline".split()
)}, **{name: 1 for name in (
    "label ref eqref pageref autoref cref Cref nameref url footnotetext textsuperscript textsubscript "
    "vspace hspace input include".split()
)}, **{name: 1 for name in TEXT_COMMANDS | TITLES | MOVING | LABELLED}, href=2, textcolor=2, colorbox=2, end=1)
ARITY.update({c: 0 for c in "\\,;:! /@%&$#_{}-"})
ARITY.update({"\n": 0, "\t": 0})
# control symbols that typeset a character: a word may end right after one
CHAR_SYMBOLS = frozenset("%&$#_{}")
# environments that take no mandatory argument (an optional one is fine)
PLAIN_ENVS = frozenset(
    "document abstract itemize enumerate description quote quotation verse center flushleft flushright "
    "theorem lemma proposition corollary definition remark example proof assumption claim conjecture note "
    "figure table figure* table*".split())
# the lists: their items' text is prose
LISTS = frozenset("itemize enumerate description".split())
# the only environments whose text is prose, where a mark may go; in any other environment
# (tabular, array, a float, a theorem, a quote, a minipage, ...) no mark goes
PROSE_ENVS = frozenset(["document"]) | LISTS
# the text commands and titles whose argument is not prose: no mark goes in it
NOT_PROSE_ARGS = {"footnote": "in a footnote (not prose)", "caption": "in a caption (not prose)"}
MATH_ENVS = frozenset(
    "equation equation* align align* alignat alignat* flalign flalign* gather gather* multline multline* "
    "eqnarray eqnarray* math displaymath split dmath dmath*".split())
VERB_ENVS = frozenset("verbatim verbatim* Verbatim Verbatim* lstlisting minted comment alltt".split())
NONTEXT_ENVS = frozenset("tikzpicture pgfpicture picture axis forest tikzcd".split())
NOT_A_START = set("{}$&#^_~%[]*")
CONTROL = re.compile(r"\\([A-Za-z]+|.)", re.S)
ENV_NAME = re.compile(r"\s*\{([^{}]*)\}")
# what may follow the end of a word: a TeX space, a tie
END_FOLLOW = set(" \t\r\n~")
# closing punctuation: a word's end mark may go right before it
CLOSING = set(".,;:!?)]'")
# LaTeX's \nocorrlist: a text command adds no italic correction before these
NOCORR = set(".,")
# commands that end a word's source span (word_end): breaks, structure
WORD_STOP = frozenset(["par", "item", "begin", "end", "newline", "linebreak", "noindent", "newpage", "clearpage",
                       "\\", " ", "\n", "\t", "label"]) | TITLES
WORD_START = re.compile(r"(?<![^\s{~])\S")


def _arity(name):
    """The mandatory arguments of a command (`begin:ENV`: an environment's after its
    name), or None when not known."""
    if name.startswith("begin:"):
        return 0 if name[6:] in PLAIN_ENVS else None
    return ARITY.get(name)


def _label(name):
    return "\\" + name if not name.startswith("begin:") else "\\begin{%s}" % name[6:]


def _space_before(text, at):
    """Whether TeX sees a space (or a paragraph end) right before `at`: the source has
    one there that no % comment ate (a line ending in % joins the next line to it)."""
    i = at
    while i > 0 and text[i - 1] in " \t":
        i -= 1
    if i == at and (i == 0 or text[i - 1] != "\n"):
        return i == 0
    if i > 0 and text[i - 1] != "\n":
        return True                       # spaces on the same line
    end = i - 1                           # the line end before `at`
    while end >= 0:
        start = text.rfind("\n", 0, end) + 1
        line = text[start:end]
        cut = _code_end(line)
        if cut == len(line):
            return True                   # the line end is a space (or ends a paragraph)
        if line[:cut].strip():
            return line[:cut][-1] in " \t"   # "word %": the space before the %
        end = start - 1                   # a line with only a comment: TeX sees nothing of it
    return True


def _typeset_end(tok):
    """Whether the token TeX saw last leaves the paragraph right after typeset text:
    a character, a group around such, a fully read inline command, a character symbol."""
    if not tok:
        return False
    if tok[0] == "char":
        return True
    if tok[0] == "group":
        return _typeset_end(tok[1])
    if tok[0] == "close":
        return tok[1] in INLINE and _arity(tok[1]) is not None and tok[2] >= _arity(tok[1])
    return tok[0] == "cs" and tok[1] in CHAR_SYMBOLS


def end_follows(text, i):
    """The word-end rule of every end mark (comment, word and line marks): whether
    what follows offset i lets a word that ends there (right after typeset text)
    have its end mark at i: a TeX space, a line end, the file's end, a tie, closing
    punctuation, \\label, or a % comment after which the word cannot go on (a blank
    line, the file's end, \\par, \\end, \\item, \\label, or another such comment
    line). A closing brace is judged by the scan (`check_ends`), which knows what it
    closes."""
    n = len(text)
    if i >= n:
        return True
    c = text[i]
    if c in END_FOLLOW or c in CLOSING:
        return True
    if text.startswith("\\label", i) and not text[i + 6:i + 7].isalpha():
        return True
    if c == "%":
        j = text.find("\n", i)
        if j < 0:
            return True
        k = j + 1
        while k < n and text[k] in " \t":   # TeX drops a line's leading spaces
            k += 1
        if k >= n or text[k] == "\n":
            return True
        if text[k] == "%":
            return end_follows(text, k)
        return any(text.startswith(w, k) and not text[k + len(w):k + len(w) + 1].isalpha()
                   for w in ("\\par", "\\end", "\\item", "\\label"))
    return False


def check(text, offsets, main=False):
    """For each offset of `offsets` in `text` (a .tex file; `main`: it has a preamble),
    None when a mark at a word's start there is exact and safe, else the reason why
    not."""
    return _scan(text, offsets, (), main)[0]


def check_ends(text, offsets, main=False):
    """For each offset of `offsets` in `text`, the end of a word or of a comment's
    text: (where the mark goes, None) when a mark there is exact and safe, else
    (None, the reason why not). The mark goes at the offset, or for a range ending
    with the brace that closes a title, just inside it (before that brace), or after
    the closing braces of text commands and groups the text ends in."""
    return _scan(text, (), offsets, main)[1]


def contexts(text, offsets, main=False):
    """For each offset of `offsets` in `text` (each a token's start, such as the
    backslash of an \\input), None when the text there is prose, else the reason
    why not."""
    return _scan(text, (), (), main, offsets)[2]


def _scan(text, starts, ends, main, places=()):
    want = sorted(set(starts))
    wend = sorted(set(ends))
    wctx = sorted(set(places))
    out, out_end, out_ctx = {}, {}, {}
    root = {"text": not main, "why": "in the preamble", "kind": "root"}
    stack = [root]
    math = None
    last = None           # the last token TeX sees: ("cs", name) | ("close", cmd, args) | ("open",) | ("char",)
    #                       | ("group", the last token inside) | ("par",)
    pending = None        # (cmd, mandatory args read): a command whose next {...} or [...] is its argument
    closed = None         # the last `}`: {"at", "frame", "last": the token before it}
    carried = []          # end queries moved past a closing brace, judged again at the next token
    loose = False         # the typeset characters since the last other token may be a command's arguments
    lead = False          # at the first token of an item's text, or of a paragraph in a list: microtype's
    #                       \leftprotrusion reads that token to set its letter into the margin, and a mark
    #                       there would hide the letter from it (the line would move)
    q = 0                 # the next query in `want`
    qe = 0                # the next query in `wend`
    qc = 0                # the next query in `wctx`
    i, n = 0, len(text)

    def skip_to(end, reason):
        nonlocal q, qe
        while q < len(want) and want[q] < end:
            if want[q] >= i:
                out[want[q]] = reason
            q += 1
        while qe < len(wend) and wend[qe] < end:
            if wend[qe] == i:     # right before what is skipped (a % comment): judged
                end_here(wend[qe])
            else:
                out_end.setdefault(wend[qe], (None, reason))
            qe += 1
        for origin in carried:
            out_end[origin] = (None, reason)
        carried.clear()

    def end_math():
        """The math ends: a `[` opened in it and not closed was no optional argument (a
        command whose optional argument it is would have closed it), as in the half-open
        interval `[0,1)`; TeX typesets it as a character, so its frame goes."""
        nonlocal math, lead
        for k in range(1, len(stack)):
            if stack[k]["kind"] == "opt" and stack[k].get("math") is math:
                lead = stack[k]["lead"]
                del stack[k:]
                break
        math = None

    def end_here(origin):
        """Judge an end query at i (a token's start), or carry it past the `}` there."""
        verdict = judge_end()
        if verdict == "carry":
            carried.append(origin)
        else:
            out_end[origin] = verdict

    def query():
        """The queries at i (a token's start), if any."""
        nonlocal q, qe, qc
        while qc < len(wctx) and wctx[qc] <= i:
            out_ctx[wctx[qc]] = context() if wctx[qc] == i else "inside a token"
            qc += 1
        while q < len(want) and want[q] < i:
            out.setdefault(want[q], "inside a token")
            q += 1
        if q < len(want) and want[q] == i:
            out[i] = judge()
            q += 1
        while qe < len(wend) and wend[qe] < i:
            out_end.setdefault(wend[qe], (None, "inside a token"))
            qe += 1
        now = list(carried)
        carried.clear()
        if qe < len(wend) and wend[qe] == i:
            now.append(wend[qe])
            qe += 1
        for origin in now:
            end_here(origin)

    def context():
        if math:
            return "in math"
        for frame in stack:
            if not frame["text"]:
                return frame["why"]
            if frame["kind"] == "env" and frame["env"] not in PROSE_ENVS:
                return "in a {} environment (not prose)".format(frame["env"])
            if frame.get("cmd") in NOT_PROSE_ARGS:
                return NOT_PROSE_ARGS[frame["cmd"]]
        return None

    def in_list():
        return any(f["kind"] == "env" and f["env"] in LISTS for f in stack)

    def judge():
        reason = context()
        if reason:
            return reason
        if lead:
            return "at the start of an item's text or of a paragraph in a list (microtype's \\leftprotrusion reads it)"
        c = text[i]
        cite = c == "\\" and CITE.match(text, i) and _markable(CITE.match(text, i))
        if c == "\\" and not cite:
            m = CONTROL.match(text, i)
            return "starts at a command ({})".format(m.group(0) if m else "\\")
        if c.isspace():
            return "starts at a space"
        if c in NOT_A_START:
            return "starts at `{}`".format(c)
        prev = text[i - 1] if i else "\n"
        if prev == "{":
            top = stack[-1]
            opener = top.get("opened")
            if top["kind"] not in ("text-arg", "title", "group") or opener is None or opener < 0 or not _space_before(text, opener):
                return "right after a `{` that does not start a word (a text command's, a title's or a group's)"
        elif cite and prev == "~":
            pass
        elif not _space_before(text, i):
            return ("not at a word's start (the line before ends in a % comment)" if prev == "\n"
                    else "not at a word's start (after `{}`)".format(prev))
        if last and last[0] == "cs" and _arity(last[1]) != 0:
            return "right after {}, whose arguments are not known".format(_label(last[1]))
        if last and last[0] == "close" and (_arity(last[1]) is None or last[2] < _arity(last[1])):
            return "right after an argument of {}, which may take more".format(_label(last[1]))
        return None

    def judge_end():
        """-> (where, None) | (None, reason) | "carry" (past the `}` at i)."""
        reason = context()
        if reason:
            return None, reason
        if closed and closed["at"] == i - 1 and closed["frame"].get("kind") == "title":
            # the range ends with the brace closing a title: its text ends just inside it
            if _typeset_end(closed["last"]):
                return i - 1, None
            return None, "the title does not end in typeset text"
        if not _typeset_end(last):
            return None, "not right after typeset text"
        if last == ("char",) and loose:
            return None, "the word may be a command's argument"
        c = text[i] if i < n else ""
        if closed and closed["at"] == i - 1 and closed["frame"].get("cmd") in FONT_COMMANDS:
            if c in NOCORR and _typeset_end(closed["last"]):
                # `\emph{x}.`: just inside the brace (no italic correction comes before `.` or `,` either way)
                return i - 1, None
            # the command may end in an italic correction kern; marks between it and what follows
            # change the line (with microtype's font expansion in LuaTeX the line's glyphs scale)
            return None, "right after the closing brace of \\{} (its italic correction)".format(closed["frame"]["cmd"])
        if end_follows(text, i):
            return i, None
        if c == "}":
            top = stack[-1]
            if top["kind"] == "title" or top.get("cmd") == "footnote":
                return i, None
            if top["kind"] in ("text-arg", "group"):
                return "carry"
            return None, "before the end of an argument"
        return None, "not at a word's end (before `{}`)".format(c) if c else "at the end of the file"

    while i < n:
        c = text[i]
        if c == "%":
            end = text.find("\n", i)
            end = n if end < 0 else end + 1
            skip_to(end, "in a % comment")
            i = end
            continue
        if c in " \t\n\r":
            j = i
            while j < n and text[j] in " \t\r\n":
                j += 1
            query()
            skip_to(j, "at a space")
            if text.count("\n", i, j) >= 2:   # a blank line: a paragraph end
                last, pending = ("par",), None
                lead = lead or in_list()
            i = j
            continue
        query()
        was, lead = lead, False   # the lead goes on only past a space, a `{`, a text command and \item's [...]
        if c == "\\":
            m = CONTROL.match(text, i)
            if not m:
                i += 1
                continue
            name, end = m.group(1), m.end()
            skip_to(end, "inside a command name" if name.isalpha() else "between a backslash and its command")
            i = end
            if name == "verb" or name == "verb*":
                if i < n and text[i] == "*":
                    i += 1
                close = text.find(text[i], i + 1) if i < n else -1
                close = n if close < 0 else close + 1
                skip_to(close, "in \\verb")
                i, last, pending = close, ("char",), None
                continue
            if name in ("begin", "end"):
                e = ENV_NAME.match(text, i)
                if not e:
                    last, pending = ("cs", name), (name, 0)
                    continue
                env = e.group(1).strip()
                skip_to(e.end(), "in an environment's name")
                i = e.end()
                if name == "begin":
                    if env in VERB_ENVS:
                        stop = re.compile(r"\\end\s*\{%s\}" % re.escape(env)).search(text, i)
                        stop = n if not stop else stop.end()
                        skip_to(stop, "in a verbatim environment")
                        i, last, pending = stop, ("char",), None
                        continue
                    if env in MATH_ENVS and not math:
                        math = {"close": env}
                    if env == "document" and main:
                        root["text"] = True
                    stack.append({"kind": "env", "env": env, "text": env not in NONTEXT_ENVS,
                                  "why": "in a {} environment".format(env)})
                    key = "begin:" + env
                    last, pending = ("close", key, 0), (key, 0)
                else:
                    if math and math["close"] == env:
                        end_math()
                    for k in range(len(stack) - 1, 0, -1):
                        if stack[k]["kind"] == "env" and stack[k]["env"] == env:
                            del stack[k:]
                            break
                    if env == "document" and main:
                        root.update(text=False, why="after \\end{document}")
                    last, pending = ("close", "end", 1), None
                continue
            if name in ("(", "["):
                math = math or {"close": "\\)" if name == "(" else "\\]"}
                last, pending = ("char",), None
                continue
            if name in (")", "]"):
                ended = math and math["close"] == "\\" + name
                if ended:
                    end_math()
                # after a display (\]) TeX drops the next space; a mark there would keep it
                last, pending = (("display",) if ended and name == "]" else ("char",)), None
                continue
            last, pending = ("cs", name), (name, 0)
            lead = name == "item" or (name == "par" and in_list()) or (was and name in TEXT_COMMANDS)
            if i < n and text[i] == "*" and name.isalpha():   # a starred form
                skip_to(i + 1, "in a command's star")
                i += 1
            continue
        if c == "$":
            two = text.startswith("$$", i)
            close = "$$" if two else "$"
            ended = math and math["close"] == close
            if ended:
                end_math()
            elif not math:
                math = {"close": close}
            i += 2 if two else 1
            # after a display TeX drops the next space; a mark there would keep it
            last, pending = (("display",) if ended and two else ("char",)), None
            continue
        after_cmd = pending and last and last[0] in ("cs", "close") and last[1] == pending[0]
        if c == "{":
            if after_cmd:
                cmd, k = pending
                if cmd in MOVING:
                    frame = {"kind": "arg", "text": False, "why": "in {}'s argument (typeset only elsewhere)".format(_label(cmd))}
                elif (cmd in TEXT_COMMANDS or cmd in TITLES) and k == 0:
                    start = i
                    while start > 0 and text[start - 1] in " \t":
                        start -= 1
                    frame = {"kind": "title" if cmd in TITLES else "text-arg", "text": True, "why": None,
                             "opened": text.rfind("\\" + cmd, 0, start)}
                else:
                    frame = {"kind": "arg", "text": False, "why": "in an argument of {}".format(_label(cmd))}
                frame.update(cmd=cmd, args=k + 1)
            else:
                frame = {"kind": "group", "text": True, "why": None, "opened": i}
            stack.append(frame)
            lead = was
            last, pending = ("open",), None
            i += 1
            continue
        if c == "}":
            frame = stack.pop() if len(stack) > 1 and stack[-1]["kind"] != "env" else None
            closed = {"at": i, "frame": frame or {}, "last": last}
            if frame and frame.get("cmd"):
                last, pending = ("close", frame["cmd"], frame["args"]), (frame["cmd"], frame["args"])
            elif frame:
                last, pending = ("group", last), None
            else:
                last, pending = ("char",), None
            i += 1
            continue
        if c == "[" and after_cmd:
            cmd, k = pending
            stack.append({"kind": "opt", "text": False, "why": "in an optional argument of {}".format(_label(cmd)),
                          "cmd": cmd, "args": k, "lead": was, "math": math})
            last, pending = ("open",), None
            i += 1
            continue
        if c == "]" and stack[-1]["kind"] == "opt":
            frame = stack.pop()
            lead = frame["lead"]
            last, pending = ("close", frame["cmd"], frame["args"]), (frame["cmd"], frame["args"])
            i += 1
            continue
        # a character: typeset, unless it is an alignment tab, a tie or a math-only character
        loose = bool(last and ((last[0] == "cs" and _arity(last[1]) != 0) or (last[0] == "close" and (
            _arity(last[1]) is None or last[2] < _arity(last[1]))) or (last == ("char",) and loose)))
        last, pending = (("char",) if c not in "&~^_#" else ("special", c)), None
        i += 1
    query()   # an end at the end of the file
    for at in want[q:]:
        out.setdefault(at, "past the end of the file")
    for at in wend[qe:] + carried:
        out_end.setdefault(at, (None, "past the end of the file"))
    for at in wctx[qc:]:
        out_ctx.setdefault(at, "past the end of the file")
    return out, out_end, out_ctx


def word_end(text, start):
    """The end of the word starting at `start` in the source: the first space, tie, %
    comment, line break or structural command outside its braces, or the `}` closing
    a brace opened before it. Inline math and command arguments in it are part of it."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n~%" and depth == 0:
            break
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                break
            depth -= 1
        elif c == "\\":
            m = CONTROL.match(text, i)
            if m and m.group(1) in WORD_STOP and depth == 0:
                break
            i = m.end() if m else i + 1
            continue
        elif c == "$" and depth == 0:
            close = text.find("$", i + 1)
            if close < 0 or "\n\n" in text[i:close]:
                break
            i = close + 1
            continue
        i += 1
    return i


def _offset(text, at):
    starts = anchor_mod._line_starts(text)
    return starts[at["line"] - 1] + at["ch"], starts[at["end_line"] - 1] + at["end_ch"]


def _read_text(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        return data, data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None


def insert_marks(text, inserts):
    """`text` with each (offset, ..., mark) of `inserts` put in at its offset; marks at
    the same offset in the order of their tuples."""
    out, prev = [], 0
    for item in sorted(inserts):
        out += (text[prev:item[0]], item[-1])
        prev = item[0]
    out.append(text[prev:])
    return "".join(out)


def _comment_marks(name, text, threads, blob, main, ids, made, skip, number=0):
    """The end marks of the comments `threads` of file `name` (its build text `text`, its file
    number `number`): [(offset, mark)]; puts each mark's number (citemarks.mark_key) in `ids`
    and its thread in `made`, calls skip(thread, reason, line)."""
    base = anchor_mod.text_id(text)
    places = []
    for t in threads:
        a = t["anchor"]
        at, _ = anchor_mod.relocate(text, a, blob(a["base"]) if a.get("base") else None)
        if at["status"] == "removed":
            skip(t, "its text is not in the file: " + at.get("reason", ""))
            continue
        start, end = _offset(text, at)
        places.append((t, start, end, at["line"]))
    verdicts = check_ends(text, [p[2] for p in places], main=name == main)
    inserts = []
    for t, start, end, line in places:
        where, reason = verdicts[end]
        if reason:
            skip(t, reason, line)
            continue
        if any(where == w for w, _ in inserts):
            skip(t, "another comment ends at the same place", line)
            continue
        key = mark_key(number, len(inserts))
        ids[key] = t["id"]
        made[t["id"]] = {"file": name, "line": line, "base": base, "start": start, "end": end}
        inserts.append((where, "\\rdpm{%d}" % key))
    return inserts


def _word_spans(text, main):
    """The words of a file's build text `text` that get marks: [(start, end, where its
    end mark goes or None)], `start` and `end` in the source."""
    starts = [m.start() for m in WORD_START.finditer(text)]
    verdicts = check(text, starts, main=main)
    spans = [(s, word_end(text, s)) for s in starts if verdicts[s] is None]
    spans = [(s, e) for s, e in spans if e > s]
    ends = check_ends(text, [e for _, e in spans], main=main)
    return [(s, e, ends[e][0] if ends[e][1] is None else None) for s, e in spans]


def _word_marks(name, text, main, number=0, cache=scancache.NONE):
    """The word marks of file `name` (its build text `text`, its file number `number`), its
    words numbered from 0 (citemarks.mark_key): ([(offset, mark)], [[start, end] in the
    source of each word marked]).
    `cache`: a scancache.ScanCache for the scan (_word_spans)."""
    words = []
    inserts = []
    for k, (s, e, end) in enumerate(cache.get("words", text, lambda: _word_spans(text, name == main), name == main)):
        b = mark_key(number, 2 * k)
        words.append([s, e])
        inserts.append((s, "\\rdw{%d}" % b))
        if end is not None:
            inserts.append((end, "\\rdw{%d}" % (b + 1)))
    return inserts, words


# a file included by name: \input{f}, \include{f}, \subfile{f}; \import{dir}{f}, \subimport{dir}{f}
INCLUDE = re.compile(r"\\(input|include|subfile)\s*\{([^{}]+)\}|\\(import|subimport|inputfrom|subinputfrom)\*?\s*\{([^{}]*)\}\s*\{([^{}]+)\}")


def _included(includer, groups):
    """The files a match of INCLUDE in `includer` may name: LaTeX reads \\input's
    name from the root, and inside an \\import (import package) from the importing
    file's folder too, so both are taken; with and without `.tex`. `groups`: the
    match's groups."""
    g = (None,) + tuple(groups)   # g[k]: the match's group k
    here = os.path.dirname(includer)
    if g[1]:
        bases = [g[2].strip(), os.path.join(here, g[2].strip())]
    elif g[3] in ("import", "inputfrom"):
        bases = [os.path.join(g[4].strip(), g[5].strip())]
    else:
        bases = [os.path.join(here, g[4].strip(), g[5].strip())]
    out = set()
    for base in bases:
        base = os.path.normpath(base).replace(os.sep, "/")
        out.update((base, base + ".tex"))
    return out


def _include_sites(text, main):
    """The files `text` includes by name (INCLUDE, outside a % comment), each with
    where it is read: [(offset, the match's groups, None or why the text is not prose there)]."""
    found, start = [], 0
    for line in text.split("\n"):
        code = line[:_code_end(line)]
        found += [(start + m.start(), m) for m in INCLUDE.finditer(code)]
        start += len(line) + 1
    if not found:
        return []
    reasons = contexts(text, [at for at, _ in found], main=main)
    return [(at, m.groups(), reasons[at]) for at, m in found]


def excluded_files(src_dir, names, main, cache=scancache.NONE):
    """The .tex files of `names` (in the build copy `src_dir`) whose text is not
    prose where they are read: a file that some file of `names` includes by name
    (INCLUDE, outside a % comment) where that file's text is not prose (the
    preamble, a tabular, a float, a macro's definition, ...), and every file such a
    file includes. A file that no file includes by name (only a macro reads it) is
    read as prose at its top level. `cache`: a scancache.ScanCache for the scans.
    -> {name: reason}"""
    names = {n for n in names if n.endswith(".tex")}
    sites = []   # (includer, included, None or the reason its text is not prose there)
    for name in sorted(names):
        text = _read_text(os.path.join(src_dir, name))[1]
        if text is None:
            continue
        for _at, groups, reason in cache.get("includes", text, lambda: _include_sites(text, name == main), name == main):
            for other in _included(name, groups) & names:
                sites.append((name, other, reason))
    out, changed = {}, True
    while changed:
        changed = False
        for includer, other, reason in sites:
            if other in out or not (reason or includer in out):
                continue
            out[other] = ("{} reads the file where its text is not prose ({})".format(includer, reason) if reason
                          else "{} reads the file, and its text is not prose there".format(includer))
            changed = True
    return out


def instrument(src_dir, source_dir, main, threads, blob, files=(), cache=scancache.NONE):
    """Mark the end of each source comment of `threads` (open or resolved) and the
    words of the .tex files `files` in the build copy `src_dir` of the project at
    `source_dir`, and load the macros on the \\documentclass line of `main`. A file
    is marked only when its copy in the build is the file on disk; a comment only
    when its text is in it (anchor.relocate from its base, `blob(sha)` -> text) and
    its end is a safe place (`check_ends`). `cache`: a scancache.ScanCache for the
    scans of the files' text.
    -> {"ids": {N: thread id}, "made": {thread id: {"file", "line", "base", "start", "end"}},
        "skipped": [{"id", "file", "line", "reason"}], "originals": {name: bytes},
        "words": {"files": [{"file", "base"}], "words": [[file index, start, end]]},
        "word_ranges": {file number: [index of its first word in "words", its words]},
        "inserts": {name: [(offset in the original text, inserted text)]},
        "excluded": {name: reason}} (N: each comment mark's number; file number: citemarks.file_numbers
    of `files`, then the other files commented; inserts: what was put into each file, so linemarks.py
    can add its marks to the same text; excluded: the files with no marks, `excluded_files`)"""
    by_file, skipped = {}, []
    for thread in threads:
        a = thread.get("anchor") or {}
        if a.get("type") == "source" and thread.get("status") in ("open", "resolved"):
            by_file.setdefault(a["file"], []).append(thread)
    word_files = sorted(f for f in set(files) if f.endswith(".tex"))
    ids, made, originals, inserted, word_ranges = {}, {}, {}, {}, {}
    words = {"files": [], "words": []}
    numbers = file_numbers(files, by_file)
    excluded = excluded_files(src_dir, set(by_file) | set(word_files) | {main}, main, cache)
    for name in sorted(set(by_file) | set(word_files)):
        commented = by_file.get(name, [])

        def skip(thread, reason, line=None):
            skipped.append({"id": thread["id"], "file": name, "line": line or thread["anchor"].get("line"), "reason": reason})
        data, text = _read_text(os.path.join(src_dir, name))
        disk = _read_text(os.path.join(source_dir, name))[0]
        if text is None or not name.endswith(".tex"):
            for t in commented:
                skip(t, "not a .tex file of the build")
            continue
        if name in excluded:
            for t in commented:
                skip(t, excluded[name])
            continue
        if disk != data:
            for t in commented:
                skip(t, "the build's copy of the file is not the file on disk (a skip-parts build's main file, or an edit during the build)")
            continue
        inserts = _comment_marks(name, text, commented, blob, main, ids, made, skip, numbers[name]) if commented else []
        if name in word_files:
            more, spans = _word_marks(name, text, main, numbers[name], cache)
            inserts += more
            if spans:
                index = len(words["files"])
                word_ranges[numbers[name]] = [len(words["words"]), len(spans)]
                words["files"].append({"file": name, "base": anchor_mod.text_id(text)})
                words["words"] += [[index, s, e] for s, e in spans]
        if not inserts:
            continue
        marked = insert_marks(text, inserts)
        originals[name] = data
        inserted[name] = sorted(inserts)
        with open(os.path.join(src_dir, name), "w", encoding="utf-8") as handle:
            handle.write(marked)
    # the macros, on main's \documentclass line (main may hold marks itself)
    path = os.path.join(src_dir, main)
    mdata, mtext = _read_text(path)
    m = DOCUMENTCLASS.search(mtext or "")
    if originals and m:
        originals.setdefault(main, mdata)
        load = "\\makeatletter\\input{%s}\\makeatother" % MACRO_FILE
        # nothing is marked in the preamble: \documentclass is where it was in the original
        inserted.setdefault(main, []).insert(0, (m.start(), load))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(mtext[:m.start()] + load + mtext[m.start():])
        with open(os.path.join(src_dir, MACRO_FILE), "w", encoding="utf-8") as handle:
            handle.write(MACROS)
    elif originals:   # no \documentclass in main: the marks would be undefined; put every file back
        for name, data in originals.items():
            with open(os.path.join(src_dir, name), "wb") as handle:
                handle.write(data)
        skipped += [dict(made[i], id=i, reason="no \\documentclass in the main file") for i in ids]
        ids, made, originals, words, inserted, word_ranges = {}, {}, {}, {"files": [], "words": []}, {}, {}
    return {"ids": ids, "made": made, "skipped": skipped, "originals": originals, "words": words, "inserts": inserted,
            "excluded": excluded, "word_ranges": word_ranges}


def _rows(path, width):
    """The rows of a marks file with `width` fields, as lists of strings."""
    if not path or not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", errors="replace") as handle:
        for row in handle:
            parts = row.split()
            if len(parts) == width:
                yield parts


def _pt(value):
    """A TeX dimension `8.39996pt` in PDF points (bp), or None."""
    try:
        return float(value[:-2]) * 72 / 72.27 if value.endswith("pt") else None
    except ValueError:
        return None


def read(path, instrumented, pdf):
    """Join `<job>.rdpin` with the PDF's `rdpm-K` annotations for the marks
    `instrumented` made (`instrument`'s result). A mark typeset more than once,
    or not at all, gives no place (skipped, with the reason)."""
    ids, made = instrumented["ids"], instrumented["made"]
    seen = {}
    for parts in _rows(path, 5):
        try:
            n, k, page = (int(p) for p in parts[:3])
        except ValueError:
            continue
        up, down = _pt(parts[3]), _pt(parts[4])
        if n in ids and up is not None and down is not None:
            seen.setdefault(ids[n], []).append((k, page, up, down))
    rects = annotations(pdf, "rdpm", want=[row[0] for rows in seen.values() for row in rows])
    marks, skipped = {}, list(instrumented["skipped"])
    for tid in ids.values():
        rows = seen.get(tid, [])
        info = made[tid]
        if len(rows) != 1 or rows[0][0] not in rects:
            reason = ("not typeset in this build" if not rows else "typeset {} times".format(len(rows)) if len(rows) > 1
                      else "no position annotation in the PDF")
            skipped.append({"id": tid, "file": info["file"], "line": info["line"], "reason": reason})
            continue
        k, page, up, down = rows[0]
        x, y = rects[k]
        marks[tid] = dict(info, page=page, x=x, y=y, up=round(up, 2), down=round(down, 2))
    return {"version": 1, "marks": marks, "skipped": skipped}


SP_PER_BP = 65536 * 72.27 / 72


def read_words(path, instrumented):
    """Join `<job>.rdword` with the words `instrumented` marked. A word whose start
    was typeset other than once is left out; an end typeset other than once is
    left out (the word keeps its start). The marks' B are the bundle's: 2 * the word's
    index in "words" + 0 for its start, + 1 for its end."""
    words = instrumented.get("words") or {"files": [], "words": []}
    word_ranges = instrumented.get("word_ranges") or {}
    rows = []
    count = {}
    for parts in _rows(path, 6):
        try:
            n, x, y, page = (int(p) for p in parts[:4])
        except ValueError:
            continue
        number, local = divmod(n, KEY_STRIDE)   # citemarks.mark_key
        first, many = word_ranges.get(number, (0, 0))
        b = 2 * first + local
        up, down = _pt(parts[4]), _pt(parts[5])
        if local < 2 * many and up is not None and down is not None:
            rows.append([b, page, round(x / SP_PER_BP, 2), round(y / SP_PER_BP, 2), round(up, 2), round(down, 2)])
            count[b] = count.get(b, 0) + 1
    marks = [r for r in rows if count[r[0]] == 1 and count.get(r[0] - r[0] % 2) == 1]
    return {"version": 1, "files": words["files"], "words": words["words"], "marks": marks}


def empty():
    return {"version": 1, "marks": {}, "skipped": []}


def empty_words():
    return {"version": 1, "files": [], "words": [], "marks": []}


def load(path):
    """A bundle's commentmarks.json (missing or broken: no marks)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and isinstance(data.get("marks"), dict) else empty()
    except (OSError, ValueError):
        return empty()


def load_words(path):
    """A bundle's wordmarks.json.gz (missing or broken: no words)."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and isinstance(data.get("marks"), list) else empty_words()
    except (OSError, ValueError, EOFError):
        return empty_words()


def mark_for(data, thread):
    """The mark of a source comment whose anchor (placed in the current text) is the
    range of the text the mark was made in, else None. -> {"page", "x", "y", "up", "down"}"""
    m = data["marks"].get(thread.get("id"))
    a = thread.get("anchor") or {}
    if not m or a.get("type") != "source" or a.get("file") != m["file"]:
        return None
    if (a.get("base"), a.get("start"), a.get("end")) != (m["base"], m["start"], m["end"]):
        return None
    return {"page": m["page"], "x": m["x"], "y": m["y"], "up": m.get("up", 0), "down": m.get("down", 0)}


# ---- a PDF selection -> its source range ---------------------------------------------
class Words:
    """A bundle's word marks (`read_words`), for `select`."""

    def __init__(self, data):
        self.files = data["files"]
        self.words = data["words"]
        self.marks = data["marks"]
        self.lines = {}       # page -> [[y, low, high, [mark index by x]]]
        self.end_of = {}      # word -> its end mark's index
        self.start_of = {}    # word -> its start mark's index
        self.by_file = None   # file -> its words (in_file)
        self.next_start = []  # mark index -> the index of the first start mark after it, or None
        by_line = {}
        for k, (b, page, x, y, up, down) in enumerate(self.marks):
            line = by_line.setdefault((page, y), [y, y - down, y + up, []])
            line[1], line[2] = min(line[1], y - down), max(line[2], y + up)
            line[3].append(k)
            if b % 2:
                self.end_of[b // 2] = k
            else:
                self.start_of[b // 2] = k
        for (page, _), line in by_line.items():
            line[3].sort(key=lambda k: (self.marks[k][2], k))
            self.lines.setdefault(page, []).append(line)
        upcoming = None
        self.next_start = [None] * len(self.marks)
        for k in range(len(self.marks) - 1, -1, -1):
            self.next_start[k] = upcoming
            if self.marks[k][0] % 2 == 0:
                upcoming = k

    def in_file(self, name):
        """The words marked in file `name`: (base (the blob id of the text the build
        compiled), [start], [word], {end: [word]}): the starts and their words in source
        order, the words by where they end; or None."""
        if self.by_file is None:   # built whole, then shared (the server's threads)
            by_file = {}
            for w, (f, s, e) in enumerate(self.words):
                entry = by_file.setdefault(self.files[f]["file"], (self.files[f]["base"], [], [], {}))
                entry[1].append(s)
                entry[2].append(w)
                entry[3].setdefault(e, []).append(w)
            self.by_file = by_file
        return self.by_file.get(name)

    def locate(self, page, x, y):
        """The last mark at or before the point (x, y) on `page` in reading order, on the
        typeset line holding the point; None when no marked line holds it."""
        hold = [line for line in self.lines.get(page, []) if line[1] <= y < line[2]]
        if len(hold) != 1:
            return None
        at = [k for k in hold[0][3] if self.marks[k][2] <= x]
        if at:
            return at[-1]
        first = min(hold[0][3])
        return first - 1 if first > 0 else None

    def select(self, a, b, text_of):
        """The source range of the PDF selection from point `a` to point `b`
        ({"page", "x", "y"}, PDF points from the page's bottom left): from the start
        of the word at `a` to the end of the word at `b`. An edge in a word's typeset
        span gives that word; an edge after a word's end (a space, or text without a
        word mark: math, a reference) extends outward to the nearest marked word
        boundary: back to the end of the word before for the start, on to the start of
        the word after for the end. `text_of(file)`: the text the build compiled.
        -> {"file", "base", "start", "end"}, or {"error": why}"""
        ka, kb = (self.locate(int(p["page"]), float(p["x"]), float(p["y"])) for p in (a, b))
        if ka is None or kb is None:
            return {"error": "no marked line of text there (a figure, a table, display math, a margin or a heading "
                             "of the contents); select words of the text"}
        if ka > kb:
            ka, kb = kb, ka
        wa, wb = self.marks[ka][0], self.marks[kb][0]
        fa, sa, ea = self.words[wa // 2]
        fb, sb, eb = self.words[wb // 2]
        start = sa if wa % 2 == 0 else ea
        if wb % 2 == 0 and wb // 2 in self.end_of:
            end = eb
        else:   # after the word's end, or a word with no end mark: on to the next word's start
            nxt = self.next_start[kb]
            nxt = self.words[self.marks[nxt][0] // 2] if nxt is not None else None
            end = nxt[1] if nxt and nxt[0] == fb and nxt[1] >= eb else eb
        if fa != fb:
            return {"error": "the selection spans two source files"}
        name = self.files[fa]["file"]
        text = text_of(name)
        if text is None or anchor_mod.text_id(text) != self.files[fa]["base"]:
            return {"error": "{} is not the text this PDF was built from".format(name)}
        while start < end and (text[start].isspace() or text[start] == "~"):
            start += 1
        while end > start and (text[end - 1].isspace() or text[end - 1] == "~"):
            end -= 1
        if start >= end:
            return {"error": "no word there"}
        return {"file": name, "base": self.files[fa]["base"], "start": start, "end": end}


def ends_word(w, x, tolerance=0.6, after=2.0):
    """Whether an end mark at `x` sits where the PDF word box `w` ends: within
    `tolerance`, or up to `after` points past its last glyph (an italic correction,
    a superscript's script space), or inside a word that ends in closing
    punctuation, before it (end_follows)."""
    return -tolerance <= x - w[2] <= after or (w[4][-1:] in CLOSING and w[0] < x < w[2])


def verify(pdf, data):
    """Check every comment mark against the PDF's own word boxes (pdf_words): it
    must sit where a word on its page ends (ends_word), the word on its line.
    -> {"checked", "off": [mark + {"id", "near"}]}, or None without pdftotext."""
    pages = pdf_words(pdf) if data.get("marks") else None
    if pages is None:
        return None
    out = {"checked": 0, "off": []}
    for tid, mark in sorted(data["marks"].items()):
        out["checked"] += 1
        words = pages[mark["page"] - 1] if 0 < mark["page"] <= len(pages) else []
        low, high = mark["y"] - mark.get("down", 1), mark["y"] + mark.get("up", 1)   # its line
        if not any(ends_word(w, mark["x"]) and w[1] < high and w[3] > low for w in words):
            near = min(words, key=lambda w: abs(w[2] - mark["x"]) + abs(w[1] - mark["y"]), default=None)
            out["off"].append(dict(mark, id=tid, near=near[4] if near else None))
    return out
