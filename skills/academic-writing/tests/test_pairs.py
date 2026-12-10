"""Every writer rule and every planner rule has its critic check, matched by rule id anywhere under critic/."""

import unittest
from collections import defaultdict

from common import ANY_ID_RE, ID_RE, SKILL, md_files, report, rule_lines


def stems(tree, actor):
    out = defaultdict(list)
    for rel in md_files(tree):
        for a, s in rule_lines(SKILL / rel):
            if a == actor:
                out[s].append(rel)
    return out


class Pairs(unittest.TestCase):
    def _check(self, tree, actor):
        have = set(stems("critic", "C"))
        missing = ["%s:%s (%s)" % (actor, s, ", ".join(f)) for s, f in sorted(stems(tree, actor).items()) if s not in have]
        report("%s rules with no C: check under critic/" % actor, missing)
        return missing

    def test_writer_rules_have_critic_checks(self):
        self.assertEqual(self._check("writer", "W"), [])

    def test_planner_rules_have_critic_checks(self):
        self.assertEqual(self._check("planner", "P"), [])

    def test_critic_checks_have_a_rule_or_are_critic_only(self):
        rules = set(stems("writer", "W")) | set(stems("planner", "P"))
        orphans = sorted(s for s in stems("critic", "C") if s not in rules)
        # Critic-only checks exist by design (protocol, claims, math, revise, reverse outline); listed for review.
        report("critic-only checks (no W: or P: twin)", orphans)

    def test_angle_rules_are_all_checked(self):
        self.assertEqual({s for a, s in rule_lines(SKILL / "planner/angles.md")}, {"G-2", "G-3", "G-4", "G-5"})

    def test_one_text_per_id(self):
        # Within one tree an id keeps one text; a plan check and a text check of one stem may differ.
        texts = defaultdict(set)
        for tree in ("planner", "writer", "critic/plan", "critic/text", "critic/voice", "run"):  # a reader question is reworded per unit
            for rel in md_files(tree):
                for key, text in rule_lines(SKILL / rel).items():
                    texts[(tree,) + key].add(text)
        clashes = ["%s %s:%s" % k for k, v in texts.items() if len(v) > 1]
        self.assertEqual(clashes, [], "one rule id with different texts")

    def test_every_rule_id_has_a_known_stem(self):
        bad = []
        for tree in ("planner", "writer", "critic", "blind-reader", "run"):
            for rel in md_files(tree):
                for line in (SKILL / rel).read_text(encoding="utf-8").splitlines():
                    for m in ANY_ID_RE.finditer(line):
                        if not ID_RE.fullmatch(m.group(0)):
                            bad.append("%s: %s" % (rel, m.group(0)))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
