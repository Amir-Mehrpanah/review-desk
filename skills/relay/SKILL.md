---
name: relay
description: Selects and assembles the micro-skill files an agent needs, by table lookup. Use whenever an agent is about to be briefed for a task covered by a skill that ships a routing.json (run `relay.py list` to see which), and whenever a skill is being split into micro-skills or a routed skill has been edited. The orchestrator or workflow fixes the descriptor; the working agent receives the selected text in its prompt or the exact resolve command to run, and never chooses a descriptor or opens a skill file.
---

# relay

A skill that ships `routing.json` is registered here by discovery. Its content lives in small
files; a descriptor (a few `dimension=value` pairs) selects which of them a task needs. The
selection is a table lookup done by a script, so the same descriptor always delivers the same text.

`R=~/.claude/skills/relay/scripts/relay.py` (Python 3.10, standard library only).

## Use (a): brief a working agent

1. `python3 $R list` shows the registered skills; `python3 $R describe <skill>` shows a skill's
   dimensions, values and definitions.
2. Choose the descriptor. When the request is free text, give `classify.md`, the request and the
   `describe` output to a small model; constrain its output with `python3 $R schema --output <skill> ...`.
3. `python3 $R resolve <skill> dim=value[,value2] ... [+ <skill2> dim=value ...]`, or
   `python3 $R resolve --from <classifier-output.json>`.
4. Give the working agent the output pasted unchanged and whole, or the exact `resolve` command
   with that descriptor to run first and apply as its rules; it then returns the manifest hash
   it got, and a different hash stops the work. Log the manifest line (files, lines, hash).

The orchestrator or workflow fixes the descriptor and runs `resolve` itself or through a small
relay agent; the working agent never chooses a descriptor or opens a skill file directly. A
dimension left out selects nothing: only `always` files and matching routes are sent.

## Use (b): after any change to a routed skill

`python3 $R check [<skill>] [--strict]` must exit 0 before the skill is used.
`python3 $R explain <skill> dim=value ...` shows which routes matched and why. To split a skill
into micro-skills, follow `contract.md` and finish with `check --strict`.

## Exit codes and roots

0 success; 1 `check` found errors; 2 bad request (unknown skill, dimension or value); 3 broken
table or delivered file; 4 the classifier output given to `--from` says unclassifiable.
Roots: `--root DIR` (repeatable), else `RELAY_SKILL_ROOTS`, else `~/.claude/skills` then `./.claude/skills`.
