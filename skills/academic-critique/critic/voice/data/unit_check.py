#!/usr/bin/env python3
"""Measure one unit of text and compare it with the author's measured norms (norms.json beside this file).

Usage: python3 -I unit_check.py FILE [--unit sentence|paragraph|section|document] [--genre kappa|thesis] [--json]
FILE is LaTeX or plain text; '-' reads stdin. Paragraphs are separated by blank lines.
Conventions match the norms: inline math and a display equation are one word each, a citation is zero words,
floats, captions, footnotes and comments are dropped. Python 3.10 standard library only.
Output: one line per measured value with the norm (pooled, and the range over papers A, C, D, E) and FLAG where
the unit crosses a threshold. Flags are norms for the critic to weigh, not verdicts, except "paper as subject"
(--genre kappa|thesis): an included paper as the grammatical subject of a verb, a BLOCKING item (W:N-B8).
"""
import json, re, sys, statistics as st
from pathlib import Path

NORMS = json.load(open(Path(__file__).with_name("norms.json")))
P = ["A", "C", "D", "E"]

DROP = ["figure", "table", "wrapfigure", "algorithm", "tikzpicture", "tabular", "subfigure", "comment"]
DISPLAY = ["equation", "align", "gather", "multline", "eqnarray", "displaymath"]


def strip_env(t, name, repl):
    pat = re.compile(r"\\begin\{" + name + r"\*?\}.*?\\end\{" + name + r"\*?\}", re.S)
    while True:
        n = pat.sub(repl, t)
        if n == t:
            return t
        t = n


def clean(t):
    t = re.sub(r"(?m)^[ \t]*%.*\n", "", t)
    t = re.sub(r"(?<!\\)%.*", "", t)
    for e in DROP:
        t = strip_env(t, e, "\n\n")
    for e in DISPLAY:
        t = strip_env(t, e, " DMATH ")
    t = re.sub(r"\\\[.*?\\\]|\$\$.*?\$\$", " DMATH ", t, flags=re.S)
    t = re.sub(r"(?<!\\)\$.*?(?<!\\)\$|\\\(.*?\\\)", "MATH", t, flags=re.S)
    t = re.sub(r"\\(?:caption|footnote)\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}", "", t)
    t = re.sub(r"\\label\{[^}]*\}", "", t)
    t = re.sub(r"\\(?:citet|citeauthor)\{[^}]*\}", "AUTHORCITE", t)
    t = re.sub(r"~?\\cite[pt]?\*?(?:\[[^\]]*\])*\{[^}]*\}", " CITEMARK", t)
    t = re.sub(r"\\(?:[Cc]ref|eqref|ref|autoref)\{[^}]*\}", "REFX", t)
    t = re.sub(r"(Figs?\.|Figures?|Sections?|Secs?\.|Tables?|Tabs?\.|Eqs?\.|Equations?|Appendix|Theorem|Proposition|Lemma)~?\s*(REFX)", r"\2", t)
    t = re.sub(r"\\item(?:\[[^\]]*\])?", "\n\n", t)
    t = re.sub(r"\\(?:begin|end)\{[a-z*]+\}(?:\[[^\]]*\])?", "\n\n", t)
    t = re.sub(r"\\(?:sub)*section\*?\{[^}]*\}|\\paragraph\*?\{[^}]*\}", "\n\n", t)
    for _ in range(3):
        t = re.sub(r"\\(?:textbf|textit|emph|text|textrm|mbox)\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\\(?:eg|ie)\b", lambda m: {"\\eg": "e.g.", "\\ie": "i.e."}[m.group(0)], t)
    t = re.sub(r"\\[a-zA-Z]+\*?", "", t)
    t = t.replace("~", " ").replace("{", "").replace("}", "").replace("``", '"').replace("''", '"')
    return t


ABBR = ["e.g.", "i.e.", "E.g.", "I.e.", "et al.", "cf.", "vs.", "w.r.t.", "etc.", "i.i.d.", "Fig.", "Eq.", "Sec.", "App."]


def sentences(par):
    p = par
    for i, a in enumerate(ABBR):
        p = p.replace(a, f"ABBR{i}Z")
    p = re.sub(r"(\d)\.(\d)", r"\1DOTZ\2", p)
    out = []
    for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"(]|MATH|REFX|AUTHORCITE|DMATH)", p):
        for i, a in enumerate(ABBR):
            s = s.replace(f"ABBR{i}Z", a)
        s = s.replace("DOTZ", ".").strip()
        if len(words(s)) >= 3:
            out.append(s)
    return out


def words(s):
    return re.findall(r"[A-Za-z][A-Za-z0-9'’\-]*|\d+(?:\.\d+)?%?", s.replace("CITEMARK", " "))


BE = {"is", "are", "was", "were", "be", "been", "being"}
IRREG = set("shown known given seen done made taken found written drawn chosen held kept left lost meant put read run said "
            "sent set built brought caught led proven sought undertaken begun broken spoken bound dealt overlooked".split())
NOT_PP = {"need", "speed", "indeed", "seed", "feed", "bed", "red", "hundred", "embed", "proceed", "exceed", "succeed",
          "often", "even", "open", "token", "seven", "between", "when", "then", "than", "hidden", "eigen", "screen", "green"}
ADV = {"not", "also", "then", "usually", "often", "further", "thus", "therefore", "hence", "only", "still", "always", "never",
       "typically", "commonly", "generally", "mainly", "largely", "widely", "first", "now", "either", "both"}


def passive(s):
    ws = [w.lower() for w in re.findall(r"[A-Za-z']+", s)]
    for i, w in enumerate(ws):
        if w in BE:
            j = i + 1; k = 0
            while j < len(ws) and k < 2 and (ws[j] in ADV or (ws[j].endswith("ly") and len(ws[j]) > 4)):
                j += 1; k += 1
            if j < len(ws):
                x = ws[j]
                if x in IRREG or (x not in NOT_PP and len(x) >= 4 and (x.endswith("ed") or x.endswith("en"))):
                    return True
    return False


CONN = ["However", "Moreover", "Furthermore", "In addition", "Additionally", "Thus", "Therefore", "Hence", "Consequently",
        "As a result", "Accordingly", "Since", "As", "While", "Whereas", "Although", "Though", "Because", "If", "When", "To",
        "In this", "This", "These", "Such", "Next", "Finally", "Lastly", "First", "Second", "Third", "Also", "Nonetheless",
        "Nevertheless", "Instead", "Similarly", "Likewise", "In contrast", "Conversely", "In particular", "Notably",
        "Specifically", "Importantly", "Interestingly", "Overall", "In summary", "In short", "To this end", "Here", "Then",
        "Note that", "Given", "Despite", "Unlike", "For example", "For instance", "In other words", "On the other hand",
        "In practice", "Intuitively", "Formally", "Altogether", "Recall"]
NARROW = set(NORMS["sentence"]["narrow_list"])
ADDITIVE = {"Moreover", "Furthermore", "Additionally", "In addition", "Also"}
SUBORD = {"if", "when", "while", "since", "as", "although", "though", "because", "unless", "whereas", "once", "whenever",
          "until", "given", "assuming", "provided"}
PREPS = {"in", "on", "at", "for", "with", "by", "from", "under", "over", "through", "across", "despite", "among", "unlike",
         "without", "within", "during", "throughout", "due", "according", "via", "regarding", "upon", "into", "of", "after", "before", "like"}
HEDGES = {"may", "might", "can", "could", "suggest", "suggests", "suggested", "likely", "possibly", "perhaps", "appear", "appears",
          "seem", "seems", "tend", "tends", "potentially", "approximately", "roughly", "arguably", "presumably", "plausibly",
          "somewhat", "partially", "partly", "often", "typically"}
BOOSTERS = {"significantly", "clearly", "substantially", "strongly", "indeed", "notably", "crucial", "remarkably", "always", "never",
            "evident", "evidently", "obviously", "considerably", "dramatically", "consistently", "fundamental", "fundamentally",
            "drastically", "certainly", "undoubtedly", "markedly", "sharply", "highly", "greatly", "far", "surprisingly", "striking", "strikingly"}


def connective(s):
    st_ = s.lstrip('"( ')
    for c in sorted(CONN, key=len, reverse=True):
        if re.match(re.escape(c) + r"\b", st_):
            return c
    return None


def fronted(s):
    ws = re.findall(r"[A-Za-z]+", s)
    if not ws:
        return False
    w0 = ws[0].lower()
    return w0 in SUBORD or w0 in PREPS or (w0 == "to" and "," in s[:120]) or (w0.endswith("ing") and "," in s and len(s.split(",")[0].split()) <= 12)


def colon_classes(s, item_start=False):
    out = []
    for m in re.finditer(":", s):
        before = s[:m.start()].strip(); after = s[m.end():].strip()
        nbw = len(re.findall(r"[A-Za-z]+", before))
        body = re.split(r"(?<=[a-z\]])\.\s|;", after)[0]
        segs = [x for x in re.split(r",\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", body) if x.strip()]
        lens = [len(re.findall(r"[A-Za-z]+", x)) for x in segs]
        listy = len(segs) >= 3 and max(lens[:-1]) <= 6
        if not after or re.match(r"D?MATH", after) or re.match(r"\(?([ivx]+|[a-z]|\d)\)", after) or listy \
                or re.search(r"\b(two|three|four|five|several|following)\b(\s+[\w-]+){0,8}\s*$", before) \
                or re.search(r"(as follows|defined as|given by|written as|of the form)$", before):
            out.append("lead")
        elif nbw <= 4 and m.start() < 40:
            out.append("label")
        else:
            out.append("mid")
    return out


# An included paper as the grammatical subject (kappa and thesis): a paper reference, or a group of them, that opens a
# sentence or a clause (after a comma, semicolon, colon, dash or conjunction, never after a preposition), followed by a
# verb, optionally after adverbs or a short comma phrase. The authors are the actors: "we" is the subject and the
# paper is where the work is.
PAPER_REF = r"\\c?ref\{paper:[^}]*\}"
PAPER_GROUP = re.compile(r"(?:[Pp]apers?\s*~?\s*)?" + PAPER_REF +
                         r"(?:(?:\s*,\s*|\s+)(?:and\s*)?~?\s*(?:[Pp]aper\s*~?\s*)?" + PAPER_REF + r")*")
NOT_VERB = PREPS | SUBORD | {"and", "or", "nor", "but", "the", "a", "an", "we", "our", "us", "this", "these", "that", "those",
                             "which", "who", "whose", "where", "than", "so", "its", "their", "it", "they", "s", "respectively"}
PAPER_SUBJECT = re.compile(r'(?:^["(]?|(?<=[,;:])\s*|(?<=---)\s*|\b(?:and|but|while|whereas|since|because|although|though|'
                           r'where|when|so|that|if|yet|then|thus|therefore|hence|once|as|whereby)\s+)'
                           r"PAPERREF\s*(?:\([^()]*\)\s*)?(?:CITEMARK\s*)?(?:,\s*(?:[a-z]+\s+){0,2}[a-z]+,\s*)?"
                           r"((?:[a-z]+ly\s+|(?:also|then|therefore|thus|hence|further|first|now|instead|still|only|both|"
                           r"each|in\s+turn|in\s+addition)\s+)*)([a-z][a-z'\-]*)")


def paper_subjects(raw):
    """The sentences in which an included paper (Paper~\\ref{paper:..}, Papers~\\ref{..} and \\ref{..}, \\cref{paper:..})
    is the grammatical subject of a verb, as (verb, sentence) pairs. raw is LaTeX; comments are ignored."""
    t = PAPER_GROUP.sub(" PAPERREF ", raw)
    out = []
    for p in re.split(r"\n\s*\n", clean(t)):
        for s in sentences(re.sub(r"\s+", " ", p).strip()):
            for m in PAPER_SUBJECT.finditer(s):
                if m.group(2) not in NOT_VERB:
                    out.append((m.group(2), s.replace("PAPERREF", "Paper REFX")))
    return out


def rng(d):
    vals = [d[p] for p in P]
    f = lambda v: round(v, 3) if isinstance(v, float) else v
    return f"pooled {f(d['pooled'])}, papers {f(min(vals))} to {f(max(vals))}"


def measure(text):
    pars = [sentences(re.sub(r"\s+", " ", p).strip()) for p in re.split(r"\n\s*\n", text)]
    pars = [p for p in pars if p]
    S = [s for p in pars for s in p]
    return pars, S


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    unit = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--unit=")), None)
    if "--unit" in sys.argv:
        unit = sys.argv[sys.argv.index("--unit") + 1]; args = [a for a in args if a != unit]
    genre = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--genre=")), None)
    if "--genre" in sys.argv:
        genre = sys.argv[sys.argv.index("--genre") + 1]; args = [a for a in args if a != genre]
    # a kappa or thesis unit is held to the sizes of the author's reviewed kappa sections (norms.json genre_kappa)
    K = NORMS["genre_kappa"]["overrides"] if genre in ("kappa", "thesis") else None
    raw = sys.stdin.read() if not args or args[0] == "-" else open(args[0], encoding="utf-8").read()
    text = clean(raw) if "\\" in raw or "$" in raw else raw
    pars, S = measure(text)
    if not S:
        print("no sentences found"); return
    L = [len(words(s)) for s in S]; nw = sum(L); n = len(S)
    unit = unit or ("sentence" if n == 1 else "paragraph" if len(pars) == 1 else "section" if nw < 2000 else "document")
    rep = []
    add = lambda name, val, norm, flag: rep.append({"metric": name, "value": val, "norm": norm, "flag": flag})
    sn = NORMS["sentence"]; pn = NORMS["punctuation"]; gn = dict(NORMS["paragraph"]["flags"])
    over_words = sn["length"]["flag"]["over_words"]
    if K:
        over_words = K["sentence_over_words"]
        gn.update(sentences_gt=K["paragraph_sentences_gt"], words_gt=K["paragraph_words_gt"], mean_len_gt=K["paragraph_mean_len_gt"])
    for s, w in zip(S, L):
        if w > over_words:
            add("sentence length", w, (f"reviewed kappa p90 30 to 36 by file, flag over {over_words}" if K else f"p90 {rng(sn['length']['p90'])}; over 40 words in {rng({k: v[0] / v[1] for k, v in sn['length']['gt40'].items()})} of sentences"),
                "FLAG" + (" (over 40)" if w > 40 else "") + ": " + s[:70])
        if s.count(",") >= sn["commas"]["flag"]["at_least"]:
            add("commas in a sentence", s.count(","), f"p90 3 in every paper", "FLAG: " + s[:70])
        c = colon_classes(s)
        if len(c) >= 2:
            add("colons in one sentence", len(c), "never more than one in 724 sentences", "FLAG")
        for b in ("clearly", "obviously", "dramatically"):
            if re.search(r"\b" + b + r"\b", s, re.I):
                add("booster", b, "0 uses in 15317 words", "FLAG")
    for p in pars:
        if len(p) < 2 and unit == "sentence":
            continue
        pw = [len(words(s)) for s in p]
        flags = []
        if len(p) > gn["sentences_gt"]: flags.append(f"{len(p)} sentences (flag over {gn['sentences_gt']})")
        if sum(pw) > gn["words_gt"]: flags.append(f"{sum(pw)} words (flag over {gn['words_gt']})")
        if len(p) >= 3:
            if st.mean(pw) > gn["mean_len_gt"]: flags.append(f"mean sentence length {st.mean(pw):.1f} (flag over {gn['mean_len_gt']})")
            ps = sum(passive(s) for s in p) / len(p)
            if ps > gn["passive_share_gt"]: flags.append(f"passive in {ps:.0%} of sentences (flag over 70%)")
            ns = sum(connective(s) in NARROW for s in p) / len(p)
            if ns > gn["narrow_share_gt"]: flags.append(f"narrow-list connective opens {ns:.0%} of sentences (flag over 50%)")
            fr = sum(fronted(s) for s in p[1:]) / (len(p) - 1)
            if fr > gn["fronted_body_share_gt"]: flags.append(f"fronted openers in {fr:.0%} of body sentences (flag over 70%)")
            h = 1000 * sum(w.lower() in HEDGES for s in p for w in re.findall(r"[A-Za-z']+", s)) / sum(pw)
            if h > gn["hedge_per1k_gt"]: flags.append(f"hedges {h:.0f} per 1000 words (flag over {gn['hedge_per1k_gt']})")
        if not K and any(a > 30 and b > 30 for a, b in zip(pw, pw[1:])): flags.append("two consecutive sentences over 30 words (3 of 177 paragraphs)")
        if any(a <= 12 and b <= 12 for a, b in zip(pw, pw[1:])): flags.append("two consecutive sentences of 12 words or fewer (6 of 177 paragraphs)")
        cs = [connective(s) for s in p]
        rep_c = {c for c in cs if c and cs.count(c) >= 2 and c not in ("This", "These", "As", "To", "In this")}
        if rep_c: flags.append(f"connective repeated: {', '.join(sorted(rep_c))} (1 of 173 paragraphs)")
        if sum(c in ADDITIVE for c in cs) >= gn["additive_chain_ge"]: flags.append("two or more additive connectives (2 of 173 paragraphs)")
        cc = [c for s in p for c in colon_classes(s)]
        if len(cc) >= pn["flags"]["paragraph"]["colons_ge"]: flags.append(f"{len(cc)} colons (2 or more in 2 of 263 paragraphs)")
        semis = sum(s.count(";") for s in p)
        if semis >= pn["flags"]["paragraph"]["semicolons_ge"]: flags.append(f"{semis} semicolons (2 or more in 1 of 263 paragraphs)")
        dashes = sum(len(re.findall(r"---|—", s)) for s in p)
        if dashes > pn["flags"]["paragraph"]["em_dashes_gt"]: flags.append(f"{dashes} em dashes (more than one pair in 2 of 263 paragraphs)")
        for f in flags:
            add("paragraph", p[0][:50], "", "FLAG: " + f)
    lw = [w.lower() for s in S for w in re.findall(r"[A-Za-z']+", s)]
    cc = [c for s in S for c in colon_classes(s)]
    rates = {"colon_per1k": 1000 * len(cc) / nw, "mid_colon_per1k": 1000 * cc.count("mid") / nw, "lead_colon_per1k": 1000 * cc.count("lead") / nw,
             "colon_sentence_share": sum(bool(colon_classes(s)) for s in S) / n, "semicolon_per1k": 1000 * sum(s.count(";") for s in S) / nw,
             "em_dash_per1k": 1000 * sum(len(re.findall(r"---|—", s)) for s in S) / nw}
    base = {"colon_per1k": pn["colon_per1k"], "mid_colon_per1k": pn["colon_per1k_by_class"]["mid"], "lead_colon_per1k": pn["colon_per1k_by_class"]["lead"],
            "colon_sentence_share": pn["colon_sentence_share"], "semicolon_per1k": pn["semicolon_per1k"], "em_dash_per1k": pn["em_dash_per1k"]}
    sec = pn["flags"]["section"]; secmap = {"colon_per1k": sec["colon_per1k_gt"], "mid_colon_per1k": sec["mid_colon_per1k_gt"],
                                            "semicolon_per1k": sec["semicolon_per1k_gt"], "colon_sentence_share": sec["colon_sentence_share_gt"]}
    for k, v in rates.items():
        flag = ""
        if nw >= 2000:
            b = dict(pn["flags"]["document"][k])
            if K:
                b["low"] = None if not K["document_low_bounds"] else b["low"]
                if k == "semicolon_per1k": b["high"] = K["semicolon_per1k_high"]
            if b["high"] is not None and v > b["high"]: flag = f"FLAG excess (above {b['high']})"
            if b["low"] is not None and v < b["low"]: flag = f"FLAG lack (below {b['low']})"
        elif nw >= 150 and k in secmap and v > secmap[k]:
            flag = f"FLAG excess (above section p90 {secmap[k]})"
        elif nw < 150:
            flag = "not judged: under 150 words"
        add(k, round(v, 3), rng(base[k]), flag)
    if nw >= 150:
        add("words / sentences / paragraphs", f"{nw} / {n} / {len(pars)}", "", "")
        add("sentence length mean / p90", f"{st.mean(L):.1f} / {sorted(L)[int(0.9 * (n - 1))]}", f"mean {rng(sn['length']['mean'])}; p90 {rng(sn['length']['p90'])}", "")
        add("passive share", round(sum(passive(s) for s in S) / n, 3), rng(sn["passive"]["share"]), "")
        add("'we' share", round(sum(bool(re.search(r"\bwe\b", s, re.I)) for s in S) / n, 3), rng(sn["we"]["share"]), "")
        add("hedges per 1000", round(1000 * sum(w in HEDGES for w in lw) / nw, 2), rng(sn["hedges_per1k"]), "")
        add("boosters per 1000", round(1000 * sum(w in BOOSTERS for w in lw) / nw, 2), rng(sn["boosters_per1k"]), "")
        add("narrow-list connective share", round(sum(connective(s) in NARROW for s in S) / n, 3), rng(sn["connective_narrow"]), "")
        if nw >= 2000:
            for name, val, key in [("passive share", sum(passive(s) for s in S) / n, sn["passive"]["share"]),
                                   ("hedges per 1000", 1000 * sum(w in HEDGES for w in lw) / nw, sn["hedges_per1k"])]:
                lo = 0.5 * min(key[p] for p in P); hi = 1.5 * max(key[p] for p in P)
                if not lo <= val <= hi:
                    add(name, round(val, 3), f"band {lo:.3f} to {hi:.3f}", "FLAG outside the four papers' band")
    if genre in ("kappa", "thesis"):
        for verb, s in paper_subjects(raw):
            add("paper as subject", verb, "an included paper is never the subject of a verb (W:N-B8)",
                "FLAG: make \"we\" the subject and name the paper as where the work is: " + s[:70])
    if "--json" in sys.argv:
        print(json.dumps({"unit": unit, "genre": genre, "items": rep}, indent=1)); return
    print(f"unit: {unit}; {nw} words, {n} sentences, {len(pars)} paragraphs" + ("; sizes held to the reviewed kappa sections" if K else ""))
    for r in rep:
        print(f"- {r['metric']}: {r['value']}" + (f" | norm {r['norm']}" if r["norm"] else "") + (f" | {r['flag']}" if r["flag"] else ""))


if __name__ == "__main__":
    main()
