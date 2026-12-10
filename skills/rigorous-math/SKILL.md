---
name: rigorous-math
description: How to do mathematics properly - proving stated propositions, formalizing informal claims into candidate statements, planning a proof by decomposing it into lemmas and defensible assumptions, and verifying mathematical texts. Use this skill whenever the user asks for a proof, sketch, derivation, formalization, lemma decomposition, or a check of a mathematical argument, and also whenever a request involves nontrivial symbolic manipulation, bounds, asymptotics, or theorem statements in a paper - even if the user does not say "prove" or "theorem". Applies to research-level mathematics in machine learning theory (generalization bounds, optimization, matrix analysis, probability, information theory). Do not use for routine arithmetic or a single mechanical calculation.
---

# Rigorous mathematics

Procedures for proving, formalizing, planning proofs and verifying mathematical texts, in which correctness
is established by tools - Lean 4 with Mathlib, SymPy, and seeded numerical counterexample search - and the
agent reports the tool's verdict, never its own reading. This file holds no rules. The rules for a task are
selected by the routing table in `routing.json` and delivered by the relay tool.

List the dimensions and their values:

```
python3 ~/.claude/skills/relay/scripts/relay.py describe rigorous-math
```

Get the rules for one task (give every dimension that applies; `method` may take several values):

```
python3 ~/.claude/skills/relay/scripts/relay.py resolve rigorous-math dim=value ...
```

For example, checking the identities and bounds of a paper paragraph is
`task=verify object=identity,bound output=report method=lean,symbolic,numeric`.
Read the files in the order they are returned and follow only those.

Layout: `core.md` and `route.md` (sent with every request), `task/`, `object/`, `output/`, `method/`
(one file per dimension value), `lean/` (Lean statement, search and attempt rules, sent with `method=lean`),
`scripts/` (tools). Set-up on a new machine, user space, about 11 GB:
`bash ~/.claude/skills/rigorous-math/scripts/setup_verification.sh`
(elan, a Lake project with pinned Mathlib from the prebuilt cache, and a Python venv with SymPy, NumPy, mpmath,
under `~/.local/share/rigorous-math`; pinned versions in `VERSIONS.txt` there). Tools: `lean_check.py`
(JSON verdict), `check_identity.py`, `check_bound.py`, `check_property.py`.
