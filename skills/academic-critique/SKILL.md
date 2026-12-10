---
name: academic-critique
description: Critic checks for academic prose in papers and theses - plan checks on a goal tree, rule, claim and math checks on drafted text, and the author's measured voice norms (sentence length, punctuation, wording, paragraph shape) - returning numbered issues, never a rewrite. Use this whenever an agent critiques or reviews a plan, paragraph, caption or section of a paper or thesis before it is proposed, whenever the user asks whether text reads well, is overclaimed or matches their voice, says "run the loop", "writer critique" or "critic", and whenever a writer needs the voice norms. Pair it with academic-writing (planner, writer, blind reader) and the orchestrator skill in one relay call.
---

# Academic critique

The critic's half of the academic-writing skill: checks of a plan (goal tree, angles, children) and
of text (rules, claims, math, voice), plus the voice norms measured on the author's papers. The
planner, writer and blind reader live in academic-writing. This file holds no rules.

Content is delivered only through the relay, by table lookup on a descriptor the orchestrator fixes.
Nothing in the skill folders is read directly: a working agent receives the resolved text or the
exact resolve command, and never chooses a descriptor or opens a file here.

```
python3 ~/.claude/skills/relay/scripts/relay.py describe academic-critique
python3 ~/.claude/skills/relay/scripts/relay.py resolve academic-critique actor=critic step=voice unit=paragraph voice=author ...
```

A writer with `voice=author` also resolves here, for the wording and punctuation norms:
`resolve academic-writing actor=writer ... + academic-critique actor=writer voice=author ...`.

Measuring tools: `scripts/wordcount.py FILE|-` (word and sentence counts) and
`critic/voice/data/unit_check.py FILE` (voice norms and flags for a unit).
After any change: `relay.py check academic-critique --strict`, and the tests in academic-writing.
