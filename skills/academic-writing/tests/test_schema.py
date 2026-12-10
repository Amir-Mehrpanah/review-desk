"""The goal-tree and angle schemas are valid and carry the fields the planner rules require."""

import json
import unittest

from common import SKILL

try:
    import jsonschema
except ImportError:  # pragma: no cover
    jsonschema = None

GOAL = json.loads((SKILL / "planner/goal-tree.schema.json").read_text(encoding="utf-8"))
ANGLE = json.loads((SKILL / "planner/angle.schema.json").read_text(encoding="utf-8"))


def angle(i, rnd, rank, **more):
    return dict({"id": i, "round": rnd, "label": "label", "axis": "axis", "summary": "s", "foregrounds": "f",
                 "gives_up": "g", "rank": rank, "serves_takeaway": "t"}, **more)


NODE = {
    "id": "d.p2.s1", "unit": "section", "position": "body", "goal": "g", "status": "angle-chosen",
    "takeaway": {"text": "t", "motivation": "m"},
    "angle_rounds": [
        {"round": 1, "kind": "explore", "angles": [angle("r1a", 1, 1), angle("r1b", 1, 2), angle("r1c", 1, 3)]},
        {"round": 2, "kind": "variants", "base": "r1b", "feedback": "f",
         "angles": [angle("r2a", 2, 1, variant_of="r1b", change_applied="c"), angle("r2b", 2, 2, variant_of="r1b")]},
    ],
    "angle": {"chosen": "r2a", "chosen_by": "user"},
    "function": "evidence", "builds_on": "p", "prepares": "n",
    "children": [{"id": "d.p2.s1.g1", "unit": "paragraph", "position": "opening", "role": "result",
                  "shape": "point-last", "goal": "g", "status": "goal-set"}],
}


class Schema(unittest.TestCase):
    def test_required_fields_exist(self):
        props = GOAL["properties"]
        for field in ("id", "unit", "position", "role", "shape", "takeaway", "angle_rounds", "angle",
                      "function", "builds_on", "prepares", "children"):
            self.assertIn(field, props)
        self.assertIn("chosen_by", props["angle"]["properties"])
        self.assertIn("round", props["angle_rounds"]["items"]["properties"])
        for field in ("round", "rank", "serves_takeaway", "variant_of", "change_applied"):
            self.assertIn(field, ANGLE["properties"])

    @unittest.skipIf(jsonschema is None, "jsonschema is not installed")
    def test_sample_node_validates(self):
        cls = jsonschema.validators.validator_for(GOAL)
        cls.check_schema(GOAL)
        cls.check_schema(ANGLE)
        resolver = jsonschema.RefResolver.from_schema(GOAL, store={"angle.schema.json": ANGLE})
        cls(GOAL, resolver=resolver).validate(NODE)
        bad = json.loads(json.dumps(NODE))
        bad["angle"]["chosen_by"] = "planner"
        with self.assertRaises(jsonschema.ValidationError):
            cls(GOAL, resolver=resolver).validate(bad)


if __name__ == "__main__":
    unittest.main()
