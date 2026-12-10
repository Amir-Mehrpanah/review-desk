---
name: citation-grounding
description: Ground every citation of a paper or thesis in the cited paper itself - collect the \cite commands, download open-access copies into cited_papers/, have one fresh agent per citation find the shortest verbatim quote that supports the claim and judge grounded / partial / ungrounded / unavailable, check every quote and record mechanically by scripts, and write cited_papers/grounding.json, which the review desk draws as a green shield, yellow warning or red danger icon on each citation. Use this whenever the user asks for citation grounding, to check or verify citations or references of a chapter or section, whether a citation supports its sentence, to download the cited papers, or to add a citation with grounding for a claim (including review-desk comments such as "@claude put a citation here with grounding from the citation by quoting ...").
---

# citation-grounding

Grounds each `\cite` in the cited paper: a verbatim quote, a verdict and a short explanation per
(citation, key), checked by scripts, stored in `<root>/cited_papers/grounding.json` (format:
`~/review-desk/docs/grounding-format.md`). This file holds no procedure or rules.

Content is delivered only through the relay, by table lookup on a descriptor; a working agent is
never told to open a file here.

```
python3 ~/.claude/skills/relay/scripts/relay.py describe citation-grounding
python3 ~/.claude/skills/relay/scripts/relay.py resolve citation-grounding actor=orchestrator step=collect,fetch,ground,verify,record
python3 ~/.claude/skills/relay/scripts/relay.py resolve citation-grounding actor=grounder step=ground
python3 ~/.claude/skills/relay/scripts/relay.py resolve citation-grounding actor=orchestrator step=add,collect,fetch,verify,record
python3 ~/.claude/skills/relay/scripts/relay.py resolve citation-grounding actor=finder step=add
```

Scripts (Python 3 stdlib and `pdftotext`), in `scripts/`: `collect.py`, `fetch.py`, `verify.py`,
`record.py`, `accept.py` (the user marks a record supported), `check.py` (the whole store; a commit gate), with every mechanical check in `checks.py`.
Tests: `python3 -m unittest discover -s ~/.claude/skills/citation-grounding/tests`.
After any change: `relay.py check citation-grounding --strict` and the tests.
