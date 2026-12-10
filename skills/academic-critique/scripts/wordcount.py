#!/usr/bin/env python3
"""Count the words and sentences of a LaTeX passage with the same conventions as the voice norms:
inline math and a display equation are one word each, a citation is zero words, an author citation
(\\citet) is one, comments, floats, captions and footnotes are dropped.

Usage: python3 -I wordcount.py FILE             words and sentences of FILE ('-' reads stdin)
       python3 -I wordcount.py ORIG NEW         also prints the change, as "orig -> new"
       add --sentences to list each sentence's length, --json for machine output.
Python 3.10 standard library only.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "critic" / "voice" / "data"))
from unit_check import clean, sentences, words  # noqa: E402


def measure(text):
    paragraphs = [p for p in clean(text).split("\n\n") if p.strip()]
    sents = [s for p in paragraphs for s in sentences(" ".join(p.split()))]
    return {"words": sum(len(words(" ".join(p.split()))) for p in paragraphs),
            "sentences": len(sents), "paragraphs": len(paragraphs),
            "sentence_lengths": [len(words(s)) for s in sents]}


def read(path):
    return sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()


def main(argv):
    flags = {a for a in argv if a.startswith("--")}
    paths = [a for a in argv if not a.startswith("--")]
    if not 1 <= len(paths) <= 2 or flags - {"--sentences", "--json"}:
        print(__doc__, file=sys.stderr)
        return 2
    results = [measure(read(p)) for p in paths]
    if "--json" in flags:
        print(json.dumps(results[0] if len(results) == 1 else {"orig": results[0], "new": results[1]}))
        return 0
    for path, r in zip(paths, results):
        print("{}: {} words, {} sentences, {} paragraphs".format(path, r["words"], r["sentences"], r["paragraphs"]))
        if "--sentences" in flags:
            for i, n in enumerate(r["sentence_lengths"], 1):
                print("  sentence {}: {} words".format(i, n))
    if len(results) == 2:
        print("words: {} -> {}".format(results[0]["words"], results[1]["words"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
