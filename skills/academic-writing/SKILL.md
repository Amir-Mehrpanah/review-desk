---
name: academic-writing
description: Rules, checks and reader questions for planning, drafting, revising, critiquing and reviewing academic prose in papers and theses (title, abstract, introduction, background, related work, method, theory, experiments, results, discussion, limitations, conclusion, captions, theorem statements, appendix, rebuttal, thesis chapters and the kappa of a compilation thesis). Use this whenever the user drafts, rewrites, tightens, fixes, reframes or critiques any part of a paper or thesis, asks whether a sentence or paragraph reads well or is overclaimed, asks for a critique or review of drafted text before it is proposed, pastes LaTeX from a paper or thesis, leaves % comments in LaTeX asking for changes, says "run the loop", "writer critique" or "blind reader", or whenever an agent is about to change paper or thesis LaTeX at all. Pair it with academic-critique (the critic) and the orchestrator skill in one relay call when role agents are coordinated.
---

# Academic writing

General academic writing for papers and theses, split into micro-skill files for four actors:
the planner (goal, main takeaway, angles and children of each unit in a goal tree), the writer
(drafting or revising one unit) and the blind reader (fixed questions on the text, then a
comparison with the goal tree). The critic (plan, rules, claims, math and voice checks) is the
separate skill academic-critique; a critic call resolves there, and a writer with `voice=author`
adds `+ academic-critique actor=writer voice=author ...`. This file holds no rules.

Content is delivered only through the relay, by table lookup on a descriptor the orchestrator fixes.
Nothing in the skill folders is read directly: a working agent receives the resolved text or the
exact resolve command, and never chooses a descriptor or opens a file here.

List the dimensions, values and definitions:

```
python3 ~/.claude/skills/relay/scripts/relay.py describe academic-writing
```

Get the text for one agent call (give every dimension that applies):

```
python3 ~/.claude/skills/relay/scripts/relay.py resolve academic-writing actor=writer step=draft unit=paragraph ...
```

Paste the output, unchanged and whole, into the agent's prompt, or give the agent this exact
command to run first and apply. Several skills resolve in one
call, for example `... + rigorous-math task=verify object=identity output=report` for a math
check, or `resolve orchestrator step=filter + academic-writing run_step=filter` for the session.

The planner's structured output is validated against `planner/goal-tree.schema.json` and
`planner/angle.schema.json`, which workflow code passes as the output schema.
After any change: `relay.py check academic-writing academic-critique --strict` and `python3 -m unittest discover -s tests`.
