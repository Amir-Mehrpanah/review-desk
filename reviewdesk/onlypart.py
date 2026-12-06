"""Edited-part builds: compile the main file up to the end of the top-level part that holds
the edited files, the parts after it left out, in one engine pass, with the full build's
.aux; and fall back to the full build whenever the result could differ from the full
build's for that part. LuaLaTeX only; no per-project configuration.

A part is a top-level line of the main file's body (after \\begin{document}, outside
every group and environment) that consists of exactly one recognised \\input or
\\include. Its files are the file it names and every file those name, recursively.

Recognised forms, the only ones (a command and its argument on one line):
  \\input{NAME}    NAME resolved as TeX resolves it in the LaTeX root: NAME.tex, then NAME
                  (just NAME when it ends in .tex)
  \\include{NAME}  NAME.tex
NAME: one or more characters other than braces, backslash, #, % and white space;
relative to the LaTeX root, or absolute. Spaces or tabs may separate the command and the
brace. Any other use of a file-loading command in the body or in a part's files
(\\input NAME without braces, a NAME holding a macro, \\subfile, \\import, \\subimport,
\\inputfrom, \\includefrom, \\InputIfFileExists, \\@input, \\includestandalone, ...), a
NAME that is not a file in the LaTeX root, or unbalanced braces or environments in the
body: no edited-part build (`Unsupported`), never a guess.

The full build runs an instrumented copy of the main file (`instrument`, same line count,
so SyncTeX lines stay the source's): each part's line gets \\onlypartckpt{k} before its
inclusion and \\onlypartdone{k} after it. A shipout probe (onlypart.lua) records the pages
each part's material lands on and tags every .aux line written at shipout with the part
whose material wrote it; \\onlypartckpt and \\onlypartdone delimit the lines a part writes
at once, and \\onlypartdone records every LaTeX counter where the part ends.

`plan` writes the partial build copy: the main file as the full build runs it, with the
parts after the kept one left out; or it says why a full build is needed. Everything up to
the kept part runs as in the full build (the same sources, the same .aux read at
\\begin{document}), so the kept part starts in the full build's TeX state -- counters,
macros, glossary and citation trackers, \\appendix, page numbering, fonts -- by
construction, and its pages and the pages before it are the full build's as long as what
it reads back from the .aux is. The partial build runs in its own output directory
(`seed`, `command`): the full build's outputs are never written. `check` then compares
what the kept part wrote to the .aux and where it ended with the full build's
(`contributions`); any difference means a full build is needed.
"""
import collections
import hashlib
import os
import re
import shutil

PROBE = "onlypart-probe.lua"    # the probe's name in the build directory
OUTPUT_DIR = ".onlypart"        # the partial build's output directory, under the build directory
LEFT_OUT = "%% left out (edited-part build): "
FILE_COMMANDS = {"input", "include", "subfile", "import", "subimport", "inputfrom", "includefrom",
                 "subinputfrom", "subincludefrom", "InputIfFileExists", "includestandalone", "loadfile"}
AT_COMMANDS = ("@input", "@@input", "@iinput", "@include")
ARGUMENT = re.compile(r"[ \t]*\{([^{}\\#%\s]+)\}")
RECORD = re.compile(r"\\onlypartpage\{(\d+)\}" + r"\{(-?\d+)\}" * 6)
SIGNATURE = re.compile(r"\\onlypartsig\{([0-9a-f]+)\}")
WRITE_MARK = re.compile(r"\\onlypartw\{(\d+)\}")
# where a part starts: whether TeX holds material a page break would ship (onlypart.lua, M.pending);
# every LaTeX counter follows, one per line, then "}"
BEGIN_MARK = re.compile(r"\\onlypartB\{(\d+)\}\{\\onlypartpending\{([01])\}")
END_MARK = re.compile(r"\\onlypartE\{(\d+)\}\{([0-9a-f]{32})\}\{")   # no digest (a Lua error): no record
AUX_INPUT = re.compile(r"\\@input\{([^{}]+)\}")
# the instrumentation's format, in every signature: a full build instrumented otherwise has no records
FORMAT = 2
KEEP_OUT = (".pdf", ".log", ".synctex.gz", ".synctex", ".fdb_latexmk", ".fls", ".tex")

Part = collections.namedtuple("Part", "index line kind name file files")
Plan = collections.namedtuple("Plan", "dest part reason")   # reason: why a full build is needed, else None
Decision = collections.namedtuple("Decision", "found part reason")   # decide
Contribution = collections.namedtuple("Contribution", "written immediate counters tail after")   # contributions


class Unsupported(Exception):
    """The main file or a part's file uses a form this module does not recognise."""


def _code(line):
    """The line without its comment (an unescaped %)."""
    i = 0
    while i < len(line):
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "%":
            return line[:i]
        i += 1
    return line


def _tokens(code):
    """(position, control sequence name or brace) of the line's code, in order."""
    i = 0
    while i < len(code):
        c = code[i]
        if c == "\\":
            j = i + 1
            while j < len(code) and code[j].isalpha():
                j += 1
            if j == i + 1:
                j = min(i + 2, len(code))
            yield i, code[i + 1:j]
            i = j
        else:
            if c in "{}":
                yield i, c
            i += 1


def _resolve(root, kind, name):
    tries = [name + ".tex"] if kind == "include" else ([name] if name.endswith(".tex") else [name + ".tex", name])
    for cand in tries:
        path = os.path.join(root, cand)
        if os.path.isfile(path):
            return os.path.relpath(os.path.normpath(path), root).replace(os.sep, "/")
    return None


def _inclusions(root, where, number, code):
    """The recognised inclusions of a line: [(position, end, kind, name, file)];
    Unsupported for any other use of a file-loading command."""
    out = []
    for pos, name in _tokens(code):
        rest = code[pos + 1 + len(name):]
        if name in FILE_COMMANDS or (name in ("input", "include") and rest.startswith("@")) or \
                any(code.startswith("\\" + a, pos) for a in AT_COMMANDS):
            m = ARGUMENT.match(rest)
            if name not in ("input", "include") or not m:
                raise Unsupported("{}:{}: `{}` is not a recognised \\input or \\include".format(
                    where, number, code[pos:pos + 40].strip()))
            target = _resolve(root, name, m.group(1))
            if target is None:
                raise Unsupported("{}:{}: `\\{}{{{}}}` names no file in the LaTeX root".format(
                    where, number, name, m.group(1)))
            out.append((pos, pos + 1 + len(name) + m.end(), name, m.group(1), target))
    return out


def _closure(root, rel, seen):
    """`rel` and every file it names, recursively; Unsupported as _inclusions."""
    if rel in seen:
        return seen
    seen.add(rel)
    with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle.read().split("\n"), 1):
            for _, _, _, _, target in _inclusions(root, rel, number, _code(line)):
                _closure(root, target, seen)
    return seen


def parts(root, main):
    """The main file's parts, [Part]; with the files of the body's other inclusions
    (inside a group or environment, or on a line with other code) under index 0.
    Unsupported when the body cannot be read exactly."""
    with open(os.path.join(root, main), encoding="utf-8", errors="replace") as handle:
        lines = handle.read().split("\n")
    out, other = [], set()
    braces, envs, body, ended = 0, [], False, False
    for i, line in enumerate(lines):
        code = _code(line)
        if not body:
            m = re.search(r"\\begin\s*\{document\}", code)
            if not m:
                continue
            body, code = True, code[m.end():]
            if _inclusions(root, main, i + 1, code):
                raise Unsupported("{}:{}: an inclusion on the \\begin{{document}} line".format(main, i + 1))
        m = re.search(r"\\end\s*\{document\}", code)
        if m:
            code, ended = code[:m.start()], True
        found = _inclusions(root, main, i + 1, code)
        alone = len(found) == 1 and code.strip() == code[found[0][0]:found[0][1]].strip()
        if alone and braces == 0 and not envs and not ended:
            _, _, kind, name, target = found[0]
            out.append(Part(len(out) + 1, i, kind, name, target, frozenset(_closure(root, target, set()))))
        else:
            for f in found:
                other |= _closure(root, f[4], set())
        for pos, tok in _tokens(code):
            if tok == "{":
                braces += 1
            elif tok == "}":
                braces -= 1
            elif tok in ("begin", "end"):
                env = re.match(r"\s*\{([^{}]*)\}", code[pos + len(tok) + 1:])
                if env and tok == "begin":
                    envs.append(env.group(1))
                elif env and envs and envs[-1] == env.group(1):
                    envs.pop()
                else:
                    raise Unsupported("{}:{}: unbalanced \\{} in the body".format(main, i + 1, tok))
            if braces < 0:
                raise Unsupported("{}:{}: unbalanced braces in the body".format(main, i + 1))
        if ended:
            break
    if not body or not ended or braces or envs:
        raise Unsupported("{}: no \\begin{{document}} ... \\end{{document}} with balanced braces and environments".format(main))
    if other:
        out.append(Part(0, None, None, None, None, frozenset(other)))
    return out


def _signature(found):
    return hashlib.sha1("\n".join(["format:%d" % FORMAT] + ["{}:{}".format(p.kind, p.name) for p in found if p.index])
                        .encode()).hexdigest()[:16]


def _setup(signature, alone=0):
    """The definitions put on the \\begin{document} line (one line: SyncTeX lines stay the source's).
    `alone`: the index of the part an alone build keeps (write_alone): no page before its first is
    shipped out (onlypart.lua)."""
    return ("\\makeatletter\\newattribute\\onlypartattr\\newattribute\\onlypartwattr"
            "\\directlua{onlypart=dofile(kpse.find_file(\"" + PROBE + "\"))}"
            "\\directlua{onlypart.setup(\\number\\@mainaux,\\number\\@partaux," + str(alone) + ")}"
            "\\def\\onlypartckpt#1{\\global\\onlypartattr=\\numexpr2*#1\\relax\\global\\onlypartwattr=#1"
            "\\begingroup\\let\\@partaux\\@mainaux\\immediate\\write\\@mainaux{\\string\\onlypartB{#1}\\@charlb"
            "\\string\\onlypartpending{\\directlua{tex.sprint(onlypart.pending())}}}"
            "\\let\\@elt\\@wckptelt\\cl@@ckpt\\immediate\\write\\@mainaux{\\@charrb}\\endgroup\\relax}"
            "\\def\\onlypartdone#1{\\begingroup\\let\\@partaux\\@mainaux"
            "\\immediate\\write\\@mainaux{\\string\\onlypartE{#1}{\\directlua{tex.sprint(onlypart.tail())}}\\@charlb}"
            "\\let\\@elt\\@wckptelt\\cl@@ckpt\\immediate\\write\\@mainaux{\\@charrb}\\endgroup"
            "\\global\\onlypartattr=\\numexpr2*#1+1\\relax\\global\\onlypartwattr=0\\relax}"
            "\\def\\onlypartrecord#1#2#3#4#5#6#7{\\immediate\\write\\@mainaux{\\string\\onlypartpage{#1}{#2}{#3}{#4}{#5}{#6}{#7}}}"
            "\\AddToHook{begindocument/end}{\\immediate\\write\\@mainaux{\\string\\providecommand\\string\\onlypartpage[7]{}"
            "\\string\\providecommand\\string\\onlypartB[2]{}\\string\\providecommand\\string\\onlypartE[3]{}"
            "\\string\\providecommand\\string\\onlypartw[1]{}"
            "\\string\\providecommand\\string\\onlypartsig[1]{}\\string\\onlypartsig{" + signature + "}}"
            "\\global\\onlypartattr=1\\global\\onlypartwattr=0\\relax\\output=\\expandafter{\\expandafter\\unsetattribute"
            "\\expandafter\\onlypartattr\\expandafter\\unsetattribute\\expandafter\\onlypartwattr\\the\\output}}"
            "\\AddToHook{shipout/before}{\\directlua{onlypart.ship(\\number\\ShipoutBox)}}"
            "\\AddToHook{enddocument/afterlastpage}{\\directlua{onlypart.finish()}}\\makeatother ")


def _rewrite(src_dir, main, found, kept=None, alone=None):
    """The lines of `main` with every part marked (\\onlypartckpt before its inclusion,
    \\onlypartdone after it, before any comment), and with `kept`: the parts after part
    `kept` left out (commented out). `alone`: the \\setcounter lines that start part `kept`
    alone (write_alone): every other part is left out, the counters are set before the part,
    \\end{document} follows it and every later line is left out."""
    path = os.path.join(src_dir, main)
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    for p in found:
        if not p.index:
            continue
        line = lines[p.line]
        if kept is not None and (p.index > kept or (alone is not None and p.index != kept)):
            lines[p.line] = line if line.startswith(LEFT_OUT) else LEFT_OUT + line
            continue
        end = len(_code(line))
        before, after = "", ""
        if alone is not None:
            before, after = "".join(alone), "\\end{document}"
            lines[p.line + 1:] = [LEFT_OUT + rest for rest in lines[p.line + 1:]]
        lines[p.line] = (before + "\\onlypartckpt{%d}" % p.index + line[:end] + "\\onlypartdone{%d}" % p.index + after +
                         line[end:])
    for i, line in enumerate(lines):
        if re.search(r"\\begin\s*\{document\}", _code(line)):
            lines[i] = _setup(_signature(found), kept if alone is not None else 0) + line
            break
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "onlypart.lua"), os.path.join(src_dir, PROBE))
    return lines


def instrument(src_dir, main, found=None):
    """Instrument the full build's copy of `main` in `src_dir` (rewritten in place, same
    line count, marks already put in the copy kept; the probe copied next to it).
    `found`: parts(src_dir, main) of the copy before any mark, when the caller has them.
    -> None, or why it cannot (the full build then runs as it is, and every edited-part
    build says a full build is needed)."""
    if found is None:
        try:
            found = parts(src_dir, main)
        except Unsupported as e:
            return str(e)
    if not [p for p in found if p.index]:
        return "{} has no top-level \\input or \\include in its body".format(main)
    lines = _rewrite(src_dir, main, found)
    with open(os.path.join(src_dir, main), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return None


def _aux(directory, main):
    return os.path.join(directory, os.path.splitext(os.path.basename(main))[0] + ".aux")


def records(directory, main):
    """The full build's probe records in `directory`: (signature, {part index: [page, pdf page,
    fresh, last page, last pdf page, shared end]})."""
    try:
        with open(_aux(directory, main), encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return None, {}
    sig = SIGNATURE.search(text)
    return (sig.group(1) if sig else None), {int(m.group(1)): [int(x) for x in m.groups()[1:]] for m in RECORD.finditer(text)}


def _aux_lines(directory, rel, seen):
    """The lines of the .aux `rel` (relative to `directory`) as LaTeX reads them: each
    \\@input{NAME} line replaced by the lines of NAME (an \\include's .aux)."""
    if rel in seen:
        return
    seen.add(rel)
    try:
        with open(os.path.join(directory, rel), encoding="utf-8", errors="replace") as handle:
            lines = handle.read().split("\n")
    except OSError:
        return
    for line in lines:
        m = AUX_INPUT.fullmatch(line)
        if m:
            yield from _aux_lines(directory, m.group(1), seen)
        else:
            yield line


def contributions(directory, main, index, ignore=None):
    """What part `index` wrote to the .aux files of the build in `directory`, from the marks
    of `instrument`: Contribution(written: the lines its material wrote at shipout, in order;
    immediate: the lines written at once while it was read (between \\onlypartB and
    \\onlypartE, outside \\onlypartw pairs), in order; counters: every LaTeX counter where it
    ends; tail: the digest of the typeset material TeX holds there (onlypart.lua, M.tail);
    after: every line after that record, as written), or None when the build has no such marks. `ignore`: a compiled pattern removed from
    every line (commands the caller put in the build copy that typeset nothing and are
    numbered per build)."""
    def clean(line):
        return ignore.sub("", line) if ignore else line
    written, immediate, tail, counters, after = [], [], None, None, []
    tag, window, ending, starting = None, False, None, False
    for line in _aux_lines(directory, os.path.basename(_aux(directory, main)), set()):
        if counters is not None and not RECORD.search(line):   # the probe's own records: not the document's
            after.append(clean(line))
        if starting:                   # inside an \onlypartB record: the counters where a part starts
            starting = line != "}"
            continue
        if ending is not None:         # inside an \onlypartE record: its counters
            if line == "}":
                if ending[0] == index:
                    tail, counters = ending[1], tuple(ending[2])
                ending = None
            else:
                ending[2].append(line)
            continue
        if tag is not None:            # inside an \onlypartw pair: one write's lines
            if line == "\\onlypartw{}":
                tag = None
            elif tag == index:
                written.append(clean(line))
            continue
        m = WRITE_MARK.fullmatch(line)
        if m:
            tag = int(m.group(1))
            continue
        m = BEGIN_MARK.fullmatch(line)
        if m:
            window = window or int(m.group(1)) == index
            starting = True
            continue
        m = END_MARK.fullmatch(line)
        if m:
            ending = (int(m.group(1)), m.group(2), [])
            window = window and int(m.group(1)) != index
            continue
        if window:
            immediate.append(clean(line))
    if counters is None:
        return None
    return Contribution(tuple(written), tuple(immediate), counters, tail, tuple(after))


def starts(directory, main):
    """{part index: (pending, (the \\setcounter lines of every LaTeX counter where the part
    starts))} of the instrumented build in `directory` (its \\onlypartB records); pending: TeX
    held material there that a page break would ship out."""
    out, pending, current = {}, {}, None
    for line in _aux_lines(directory, os.path.basename(_aux(directory, main)), set()):
        if current is not None:
            if line == "}":
                current = None
            else:
                out[current].append(line)
            continue
        m = BEGIN_MARK.fullmatch(line)
        if m:
            current = int(m.group(1))
            out[current], pending[current] = [], m.group(2) == "1"
    return {k: (pending[k], tuple(v)) for k, v in out.items()}


def decide(src_dir, main, edited, full_dir, engine, found=None):
    """Whether the edited files (paths relative to the LaTeX root `src_dir`) can be built
    as one part, against the full build's outputs in `full_dir`; `found`: parts(src_dir,
    main), when the caller has them. -> Decision(found, kept Part, None), or
    Decision(found, None, why a full build is needed)."""
    def full(reason):
        return Decision(found, None, reason)
    if engine != "lualatex":
        return full("the edited-part build needs LuaLaTeX, not {}".format(engine))
    if found is None:
        try:
            found = parts(src_dir, main)
        except Unsupported as e:
            return full(str(e))
    names = sorted({os.path.normpath(e).replace(os.sep, "/") for e in edited})
    if not names:
        return full("no edited file")
    holders = set()
    for name in names:
        have = [p for p in found if p.index and name in p.files]
        if not have:
            return full("{} is in no top-level part (the preamble, the main file or main-file material)".format(name))
        if any(not p.index and name in p.files for p in found):
            return full("{} is also read outside the top-level parts".format(name))
        holders |= {p.index for p in have}
    if len(holders) > 1:
        return full("the edited files are in {} top-level parts".format(len(holders)))
    index = holders.pop()
    kept = [p for p in found if p.index == index][0]
    sig, recs = records(full_dir, main)
    if sig != _signature(found) or contributions(full_dir, main, kept.index) is None:
        return full("the full build has no probe records for this main file")
    if recs.get(kept.index) is None:
        return full("{}: the full build shipped none of its material".format(kept.name))
    return Decision(found, kept, None)


def write(src_dir, main, decision, dest=None):
    """Write the partial build copy of `main` in `src_dir` for `decision` (decide; no
    reason) to `dest` (default: <main stem>-onlypart.tex beside main; it may be main
    itself, rewritten in place): the main file as the full build runs it, the parts after
    the kept one left out. Only lines are prefixed, marked or commented out: the line
    count stays, and marks already put in the copy stay. -> dest"""
    lines = _rewrite(src_dir, main, decision.found, decision.part.index)
    dest = dest or os.path.join(os.path.dirname(main), os.path.splitext(os.path.basename(main))[0] + "-onlypart.tex")
    with open(os.path.join(src_dir, dest), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return dest


def alone(decision, full_dir, main):
    """Whether the kept part of `decision` (decide; no reason) can be built alone, against the
    full build in `full_dir`: -> (the \\setcounter lines where it starts there, None), or (None,
    why not). It must start at the top of a page there (no earlier material on its first page,
    which a build without that material would lay out otherwise), and that build must have
    recorded its counters where it starts. The lines start with \\clearpage (the material
    before it, all of it main-file material then, is shipped out: onlypart.lua discards those
    pages) and, when TeX held material there in the full build that the part's own page
    break shipped out, end with an empty box, so that break ships a page there too."""
    part = decision.part
    first = starts(full_dir, main).get(part.index)
    if first is None:
        return None, "the full build recorded no counters where {} starts".format(part.name)
    if not records(full_dir, main)[1][part.index][2]:
        return None, "{}: its first page also holds earlier material in the full build".format(part.name)
    pending, counters = first
    return ("\\clearpage",) + counters + (("\\hbox{}",) if pending else ()), None


def write_alone(src_dir, main, decision, counters, dest):
    """Write the alone build copy of `main` (dest, as for `write`): the main file as the full
    build runs it, every part but the kept one left out, the kept part's counters set to
    `counters` (alone) before it, the document ended after it. The main-file material before
    it runs (the state it sets: page styles, numbering, front and main matter), but no page
    before the part's first is shipped out. -> dest"""
    lines = _rewrite(src_dir, main, decision.found, decision.part.index, alone=counters)
    with open(os.path.join(src_dir, dest), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return dest


def check_alone(full_dir, out_dir, main, part):
    """After an alone pass: None when the part started where it starts in the full build (at
    the top of a page with the same number), else why not."""
    full, mine = records(full_dir, main)[1].get(part.index), records(out_dir, main)[1].get(part.index)
    if mine is None:
        return "{}: the build alone shipped none of its material".format(part.name)
    if mine[0] != full[0]:
        return "{}: first page {} built alone, {} in the full build".format(part.name, mine[0], full[0])
    if not mine[2]:
        return "{}: its first page holds other material when built alone".format(part.name)
    return None


def plan(src_dir, main, edited, full_dir, engine, dest=None):
    """The partial build copy of `main` for the edited files (paths relative to the LaTeX
    root `src_dir`), written to `dest` (write) from the uninstrumented build copy in
    `src_dir`; the full build's outputs are read in `full_dir`. -> Plan(dest, kept Part,
    None), or Plan(None, None, why a full build is needed)."""
    d = decide(src_dir, main, edited, full_dir, engine)
    if d.reason:
        return Plan(None, None, d.reason)
    return Plan(write(src_dir, main, d, dest), d.part, None)


def seed(full_dir, out_dir, main):
    """A fresh output directory for the partial build, holding copies of the full build's
    outputs: <stem>.* (not the PDF, log, SyncTeX or latexmk files) and every .aux below
    `full_dir` (an \\include's), at the same relative paths."""
    stem = os.path.splitext(os.path.basename(main))[0]
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir)
    skip = os.path.abspath(out_dir)
    for top, dirs, files in os.walk(full_dir):
        dirs[:] = [d for d in dirs if os.path.abspath(os.path.join(top, d)) != skip and not d.startswith(".git")]
        rel = os.path.relpath(top, full_dir)
        for f in files:
            mine = rel == "." and f.startswith(stem + ".") and not f.endswith(KEEP_OUT)
            if mine or f.endswith(".aux"):
                os.makedirs(os.path.join(out_dir, rel), exist_ok=True)
                shutil.copy2(os.path.join(top, f), os.path.join(out_dir, rel, f))


def command(dest, out_dir, main):
    """One engine pass of the partial build copy `dest`, its outputs in `out_dir`, named
    after `main` (run in the LaTeX root)."""
    return ["lualatex", "-output-directory=" + out_dir, "-jobname=" + os.path.splitext(os.path.basename(main))[0],
            "-synctex=1", "-interaction=nonstopmode", dest]


def _first_difference(mine, full):
    for a, b in zip(mine, full):
        if a != b:
            return "`{}` where the full build has `{}`".format(a[:120], b[:120])
    if len(mine) > len(full):
        return "`{}` not in the full build".format(mine[len(full)][:120])
    return "`{}` missing".format(full[len(mine)][:120])


def check(full_dir, out_dir, main, part, ignore=None):
    """After the pass: None when the partial build is the full build's for the kept part,
    else why it may not be. The parts before it ran as in the full build, so the part
    started in the full build's state; what may differ is what the part reads back from the
    .aux (its own labels, citations and list entries, and the labels of the material after
    it, which the full build would move if the part ended elsewhere). So the part's .aux
    lines (`contributions`, written and immediate) must be the full build's, and so must
    every LaTeX counter where it ends and its last page; when the full build's last page of
    the part also holds later material, so must the material TeX holds where the part ends.
    For the last part nothing is left out: every .aux line written after it must be the
    full build's instead (the material after it ran in full, so this is exact). `ignore`: as for `contributions`."""
    full, mine = records(full_dir, main)[1].get(part.index), records(out_dir, main)[1].get(part.index)
    if mine is None:
        return "{}: the partial build shipped none of its material".format(part.name)
    if mine[:2] != full[:2]:
        return "{}: first page {} in the partial build, {} in the full build".format(part.name, mine[0], full[0])
    theirs, ours = contributions(full_dir, main, part.index, ignore), contributions(out_dir, main, part.index, ignore)
    if ours is None:
        return "{}: the partial build left no record of its .aux entries".format(part.name)
    for kind, a, b in (("its .aux entries written at shipout (labels, list entries)", ours.written, theirs.written),
                       ("its .aux entries written at once (citations)", ours.immediate, theirs.immediate)):
        if a != b:
            return "{}: {} changed: {}; a full build would update references to them".format(
                part.name, kind, _first_difference(a, b))
    if contributions(full_dir, main, part.index + 1) is None:
        # the last part: nothing is left out, so the pass ran the whole document from the full
        # build's .aux; when what it wrote after the part is the full build's too, the .aux
        # is a fixed point and a full build would make the same pages
        if ours.after != theirs.after:
            return "{}: the .aux entries of the material after it changed ({}); a full build would update references to them".format(
                part.name, _first_difference(ours.after, theirs.after))
        return None
    if ours.counters != theirs.counters:
        return "{}: its counters where it ends changed ({}); a full build would renumber the material after it".format(
            part.name, _first_difference(ours.counters, theirs.counters))
    if mine[3:5] != full[3:5]:
        return "{}: last page {} in the partial build, {} in the full build; a full build would move the material after it".format(
            part.name, mine[3], full[3])
    if full[5] and ours.tail != theirs.tail:
        return "{}: its last page also holds later material in the full build, and what it leaves there changed".format(part.name)
    return None
