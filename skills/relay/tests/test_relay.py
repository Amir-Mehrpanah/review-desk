"""Tests for relay.py. Run from the skill directory: python3 -m unittest discover -s tests"""

import ast
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "relay.py"
sys.path.insert(0, str(SCRIPT.parent))
import relay  # noqa: E402

COOKING = {
    "skill": "cooking",
    "contract": 1,
    "description": "Fixture skill about cooking.",
    "dimensions": {
        "course": {"starter": "a first dish", "main": "the main dish", "dessert": "a sweet dish"},
        "method": {"bake": "cooked in an oven", "fry": "cooked in a pan"},
    },
    "always": ["parts/base.md"],
    "routes": [
        {"when": {"course": "starter"}, "files": ["parts/starter.md"]},
        {"when": {"course": ["main", "dessert"]}, "files": ["parts/plating.md", "parts/base.md"]},
        {"when": {"method": "bake"}, "files": ["parts/bake.md"]},
        {"when": {"method": "fry"}, "files": ["parts/fry.md", "parts/plating.md"]},
        {"when": {"course": "dessert", "method": "bake"}, "files": ["parts/cake.md"]},
        {"when": {}, "files": ["parts/safety.md"]},
    ],
    "max_lines": 40,
}
COOKING_FILES = ["base", "starter", "plating", "bake", "fry", "cake", "safety"]

WINE = {
    "skill": "wine",
    "contract": 1,
    "description": "Fixture skill about wine.",
    "dimensions": {"colour": {"red": "a red wine", "white": "a white wine"}},
    "always": [],
    "routes": [
        {"when": {"colour": "red"}, "files": ["notes/red.md"]},
        {"when": {"colour": "white"}, "files": ["notes/white.md"]},
    ],
}


def write_skill(root, table, files, name=None, skill_md_lines=5):
    skill_dir = Path(root) / (name or table["skill"])
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "routing.json").write_text(json.dumps(table), encoding="utf-8")
    (skill_dir / "SKILL.md").write_text("\n".join("line %d" % i for i in range(skill_md_lines)) + "\n")
    for rel, text in files.items():
        path = skill_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return skill_dir


def body(title, lines=3):
    return "# %s\n" % title + "".join("text %d\n" % i for i in range(lines - 1))


class RelayCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "skills"
        self.root.mkdir()

    def fixtures(self):
        write_skill(self.root, COOKING, {"parts/%s.md" % n: body(n) for n in COOKING_FILES})
        write_skill(self.root, WINE, {"notes/red.md": body("red"), "notes/white.md": body("white")})

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                code = relay.main(["--root", str(self.root)] + list(argv), out=out)
            except SystemExit as exc:  # argparse usage errors
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def files(self, *request):
        code, out, err = self.run_cli("resolve", *request, "--format", "json", "--files-only")
        self.assertEqual(code, 0, err)
        return [(f["skill"], f["path"]) for f in json.loads(out)["files"]]

    def check(self, table, files, **kwargs):
        skill_dir = write_skill(self.root, table, files, **kwargs)
        return relay.check_skill(skill_dir)

    def assert_has(self, messages, fragment):
        self.assertTrue(any(fragment in m for m in messages), "%r not in %r" % (fragment, messages))


class MatchingTests(RelayCase):
    def setUp(self):
        super().setUp()
        self.fixtures()

    def paths(self, *pairs):
        return [p for _, p in self.files("cooking", *pairs)]

    def test_empty_descriptor_gets_always_and_empty_when(self):
        self.assertEqual(self.paths(), ["parts/base.md", "parts/safety.md"])

    def test_single_value(self):
        self.assertEqual(self.paths("course=starter"), ["parts/base.md", "parts/starter.md", "parts/safety.md"])

    def test_list_value(self):
        for course in ("main", "dessert"):
            self.assertIn("parts/plating.md", self.paths("course=" + course))
        self.assertNotIn("parts/plating.md", self.paths("course=starter"))

    def test_missing_dimension_does_not_match(self):
        # routes[4] needs course and method; method alone must not match it.
        self.assertNotIn("parts/cake.md", self.paths("method=bake"))
        self.assertNotIn("parts/cake.md", self.paths("course=dessert"))
        self.assertIn("parts/cake.md", self.paths("course=dessert", "method=bake"))

    def test_table_order_and_dedup_keep_first(self):
        self.assertEqual(self.paths("method=fry", "course=main"),
                         ["parts/base.md", "parts/plating.md", "parts/fry.md", "parts/safety.md"])

    def test_argument_order_does_not_change_result(self):
        self.assertEqual(self.paths("method=fry", "course=main"), self.paths("course=main", "method=fry"))

    def test_unknown_value_dimension_skill(self):
        for request in (["cooking", "course=soup"], ["cooking", "drink=tea"], ["baking"],
                        ["cooking", "course"], ["cooking", "course=main,"], ["cooking", "course=main,soup"],
                        ["cooking", "+"]):
            code, out, err = self.run_cli("resolve", *request)
            self.assertEqual(code, 2, request)
            self.assertEqual(out, "")
            self.assertIn("relay:", err)

    def test_several_values_in_one_dimension(self):
        both = ["parts/base.md", "parts/starter.md", "parts/plating.md", "parts/safety.md"]
        self.assertEqual(self.paths("course=starter,main"), both)
        self.assertEqual(self.paths("course=main,starter"), both)  # table order, not argument order
        self.assertEqual(self.paths("course=main", "course=starter"), both)
        self.assertEqual(self.paths("course=main,dessert"), ["parts/base.md", "parts/plating.md", "parts/safety.md"])
        self.assertEqual(self.paths("course=starter,dessert", "method=bake,fry"),
                         ["parts/base.md", "parts/starter.md", "parts/plating.md", "parts/bake.md",
                          "parts/fry.md", "parts/cake.md", "parts/safety.md"])
        self.assertNotIn("parts/cake.md", self.paths("course=starter,main", "method=bake"))

    def test_several_values_in_output_and_explain(self):
        code, out, _ = self.run_cli("resolve", "cooking", "course=main,starter", "method=fry", "--format", "json")
        data = json.loads(out)
        self.assertEqual(data["requests"][0]["descriptor"], {"course": ["main", "starter"], "method": "fry"})
        _, text, _ = self.run_cli("resolve", "cooking", "course=main", "course=starter", "course=main", "method=fry")
        self.assertIn("hash=%s request=[cooking course=main,starter method=fry]" % data["hash"], text)
        code, out, _ = self.run_cli("explain", "cooking", "course=starter,dessert")
        self.assertIn("routes[0] MATCH", out)
        self.assertIn("(all of: course=starter)", out)
        self.assertIn("routes[1] MATCH", out)
        self.assertIn("(all of: course=dessert)", out)
        self.assertIn("descriptor: cooking course=starter,dessert", out)
        code, out, _ = self.run_cli("explain", "cooking", "course=starter,main", "method=fry")
        self.assertIn("method=fry is not in [bake]", out)

    def test_explain(self):
        code, out, _ = self.run_cli("explain", "cooking", "course=dessert")
        self.assertEqual(code, 0)
        self.assertIn("routes[1] MATCH", out)
        self.assertIn("routes[0] skip", out)
        self.assertIn("course=dessert is not in [starter]", out)
        self.assertIn("descriptor has no 'method'", out)
        self.assertIn("routes[5] MATCH", out)


class ResolveOutputTests(RelayCase):
    def setUp(self):
        super().setUp()
        self.fixtures()

    def test_multi_skill(self):
        got = self.files("cooking", "course=starter", "+", "wine", "colour=red")
        self.assertEqual(got, [("cooking", "parts/base.md"), ("cooking", "parts/starter.md"),
                               ("cooking", "parts/safety.md"), ("wine", "notes/red.md")])

    def test_same_skill_twice_is_deduplicated(self):
        got = self.files("wine", "colour=red", "+", "wine", "colour=white", "+", "wine", "colour=red")
        self.assertEqual(got, [("wine", "notes/red.md"), ("wine", "notes/white.md")])

    def test_text_format(self):
        code, out, _ = self.run_cli("resolve", "cooking", "course=starter", "+", "wine", "colour=red")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "===== relay: cooking / parts/base.md =====")
        self.assertEqual(lines[1], "# base")
        self.assertIn("===== relay: wine / notes/red.md =====", lines)
        self.assertRegex(lines[-1], r"^===== relay manifest: files=4 lines=12 hash=[0-9a-f]{16} "
                                    r"request=\[cooking course=starter; wine colour=red\] =====$")

    def test_json_format_and_same_hash(self):
        _, text, _ = self.run_cli("resolve", "wine", "colour=red")
        _, raw, _ = self.run_cli("resolve", "wine", "colour=red", "--format", "json")
        data = json.loads(raw)
        self.assertEqual(data["requests"], [{"skill": "wine", "descriptor": {"colour": "red"},
                                             "files": ["notes/red.md"]}])
        self.assertEqual(data["files"][0]["text"], body("red"))
        self.assertEqual((data["file_count"], data["total_lines"]), (1, 3))
        self.assertIn("hash=%s " % data["hash"], text)

    def test_files_only_text(self):
        code, out, _ = self.run_cli("resolve", "wine", "colour=red", "--files-only")
        self.assertEqual(out.splitlines(), [str(self.root / "wine" / "notes" / "red.md")])

    def test_hash_stable_and_sensitive(self):
        def digest(*request):
            return json.loads(self.run_cli("resolve", *request, "--format", "json")[1])["hash"]
        first = digest("wine", "colour=red")
        self.assertEqual(first, digest("wine", "colour=red"))
        self.assertNotEqual(first, digest("wine", "colour=white"))
        red = self.root / "wine" / "notes" / "red.md"
        red.write_bytes(body("red").replace("\n", "\r\n").encode() + b"\r\n\r\n")
        self.assertEqual(first, digest("wine", "colour=red"))  # line endings do not matter
        red.write_text(body("red") + "one more line\n")
        self.assertNotEqual(first, digest("wine", "colour=red"))

    def test_hash_independent_of_root_location(self):
        other = Path(self._tmp.name) / "elsewhere"
        write_skill(other, WINE, {"notes/red.md": body("red"), "notes/white.md": body("white")})
        here = relay.resolve([("wine", {"colour": "red"})], relay.discover([self.root])[0])
        there = relay.resolve([("wine", {"colour": "red"})], relay.discover([other])[0])
        self.assertEqual(here["hash"], there["hash"])

    def test_broken_delivered_file_exits_3(self):
        (self.root / "wine" / "notes" / "red.md").unlink()
        self.assertEqual(self.run_cli("resolve", "wine", "colour=red")[0], 3)
        self.assertEqual(self.run_cli("resolve", "wine", "colour=white")[0], 0)

    def test_invalid_table_exits_3(self):
        (self.root / "wine" / "routing.json").write_text("{not json")
        self.assertEqual(self.run_cli("resolve", "wine", "colour=red")[0], 3)

    def test_from_classifier_output(self):
        source = Path(self._tmp.name) / "c.json"
        source.write_text(json.dumps({"requests": [{"skill": "wine", "descriptor": {"colour": "red"}}]}))
        code, out, _ = self.run_cli("resolve", "--from", str(source), "--files-only")
        self.assertEqual((code, len(out.splitlines())), (0, 1))
        source.write_text(json.dumps({"requests": [{"skill": "wine", "descriptor": {"colour": ["white", "red"]}}]}))
        code, out, _ = self.run_cli("resolve", "--from", str(source), "--files-only")
        self.assertEqual([Path(p).name for p in out.splitlines()], ["red.md", "white.md"])
        source.write_text(json.dumps({"requests": [{"skill": "wine", "descriptor": {"colour": []}}]}))
        self.assertEqual(self.run_cli("resolve", "--from", str(source))[0], 2)
        source.write_text(json.dumps({"unclassifiable": "not about food"}))
        code, _, err = self.run_cli("resolve", "--from", str(source))
        self.assertEqual(code, 4)
        self.assertIn("not about food", err)
        source.write_text(json.dumps({"requests": [{"skill": "wine", "descriptor": {"colour": "pink"}}]}))
        self.assertEqual(self.run_cli("resolve", "--from", str(source))[0], 2)


class ListDescribeSchemaTests(RelayCase):
    def setUp(self):
        super().setUp()
        self.fixtures()

    def test_list(self):
        code, out, _ = self.run_cli("list")
        self.assertEqual(out.splitlines(), ["cooking\tFixture skill about cooking.", "wine\tFixture skill about wine."])

    def test_describe(self):
        code, out, _ = self.run_cli("describe", "cooking")
        self.assertIn("dimension: course", out)
        self.assertIn("  bake: cooked in an oven", out)
        data = json.loads(self.run_cli("describe", "cooking", "--json")[1])
        self.assertEqual(data["dimensions"], COOKING["dimensions"])
        self.assertEqual(self.run_cli("describe", "nope")[0], 2)

    def test_descriptor_schema(self):
        code, out, _ = self.run_cli("schema", "cooking")
        schema = json.loads(out)
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        single, several = schema["properties"]["course"]["anyOf"]
        self.assertEqual(single, {"type": "string", "enum": ["starter", "main", "dessert"]})
        self.assertEqual(several["type"], "array")
        self.assertEqual(several["items"]["enum"], ["starter", "main", "dessert"])
        self.assertEqual(schema["properties"]["method"]["anyOf"][0]["enum"], ["bake", "fry"])
        self.assertNotIn("required", schema)

    def test_output_schema(self):
        code, out, _ = self.run_cli("schema", "--output")
        schema = json.loads(out)
        ok, unclassifiable = schema["oneOf"]
        items = ok["properties"]["requests"]["items"]["anyOf"]
        self.assertEqual([i["properties"]["skill"]["const"] for i in items], ["cooking", "wine"])
        colour = items[1]["properties"]["descriptor"]["properties"]["colour"]
        self.assertEqual(colour["anyOf"][0]["enum"], ["red", "white"])
        self.assertEqual(unclassifiable["required"], ["unclassifiable"])
        self.assertEqual(self.run_cli("schema")[0], 2)  # two skills, no --output


class DiscoveryTests(RelayCase):
    def test_roots_precedence(self):
        env = {relay.ENV_ROOTS: os.pathsep.join(["/a", "/b"])}
        self.assertEqual(relay.skill_roots(["/x"], env=env), [Path("/x")])
        self.assertEqual(relay.skill_roots(None, env=env), [Path("/a"), Path("/b")])
        project = Path(self._tmp.name) / "project"
        (project / ".claude" / "skills").mkdir(parents=True)
        self.assertEqual(relay.skill_roots(None, env={}, cwd=project),
                         [Path.home() / ".claude" / "skills", project / ".claude" / "skills"])
        self.assertEqual(relay.skill_roots(None, env={}, cwd=self._tmp.name), [Path.home() / ".claude" / "skills"])

    def test_first_root_wins_and_check_warns(self):
        second = Path(self._tmp.name) / "second"
        write_skill(self.root, WINE, {"notes/red.md": body("red"), "notes/white.md": body("white")})
        write_skill(second, WINE, {"notes/red.md": body("other"), "notes/white.md": body("white")})
        skills, shadowed = relay.discover([self.root, second])
        self.assertEqual(skills["wine"], self.root / "wine")
        self.assertEqual(len(shadowed), 1)
        out = io.StringIO()
        code = relay.main(["--root", str(self.root), "check", "--root", str(second)], out=out)
        self.assertEqual(code, 0)
        self.assertIn("shadowed", out.getvalue())

    def test_directory_without_table_is_not_registered(self):
        (self.root / "plain").mkdir()
        (self.root / "plain" / "SKILL.md").write_text("x\n")
        self.assertEqual(relay.discover([self.root])[0], {})

    def test_environment_variable_through_subprocess(self):
        self.fixtures()
        env = dict(os.environ, **{relay.ENV_ROOTS: str(self.root)})
        done = subprocess.run([sys.executable, str(SCRIPT), "resolve", "wine", "colour=white", "--files-only"],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.strip().endswith("notes/white.md"))
        done = subprocess.run([sys.executable, str(SCRIPT), "resolve", "wine", "colour=pink"],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 2)


class CheckTests(RelayCase):
    def wine(self, **changes):
        table = json.loads(json.dumps(WINE))
        table.update(changes)
        return table

    def wine_files(self):
        return {"notes/red.md": body("red"), "notes/white.md": body("white")}

    def test_clean_skill_passes(self):
        self.fixtures()
        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("ok    cooking", out)
        self.assertIn("2 skill(s): 0 error(s), 0 warning(s)", out)
        self.assertEqual(self.run_cli("check", "wine", "--strict")[0], 0)

    def test_invalid_json(self):
        skill_dir = write_skill(self.root, WINE, self.wine_files())
        (skill_dir / "routing.json").write_text("[1, 2")
        self.assert_has(relay.check_skill(skill_dir)[0], "invalid JSON")
        (skill_dir / "routing.json").write_text("[1, 2]")
        self.assert_has(relay.check_skill(skill_dir)[0], "must be a JSON object")
        self.assertEqual(self.run_cli("check")[0], 1)

    def test_schema_errors(self):
        cases = [
            ({"skill": "other"}, "but the directory is"),
            ({"contract": 2}, "\"contract\" must be 1"),
            ({"description": ""}, "\"description\""),
            ({"description": "two\nlines"}, "\"description\""),
            ({"max_lines": 0}, "\"max_lines\""),
            ({"max_lines": "40"}, "\"max_lines\""),
            ({"dimensions": []}, "\"dimensions\" must be an object"),
            ({"dimensions": {"colour": {}}}, "non-empty object"),
            ({"dimensions": {"colour": {"red": "", "white": "w"}}}, "definition of colour=red"),
            ({"dimensions": {"colour": {"red": "r", "white": "w", "off white": "x"}}}, "must match"),
            ({"always": "notes/red.md"}, "always must be a list"),
            ({"always": ["../x.md"]}, "'..'"),
            ({"always": ["/abs/x.md"]}, "must be relative"),
            ({"always": ["notes/red.txt"]}, "markdown"),
            ({"always": ["SKILL.md"]}, "not routed content"),
            ({"routes": {}}, "\"routes\" must be a list"),
            ({"routes": ["x"]}, "routes[0] must be an object"),
            ({"routes": [{"files": ["notes/red.md"]}]}, "\"when\" must be an object"),
            ({"routes": [{"when": {"colour": "red"}}]}, "routes[0].files must be a list"),
            ({"routes": [{"when": {"colour": "red"}, "files": []}]}, "delivers nothing"),
            ({"routes": [{"when": {"taste": "dry"}, "files": ["notes/red.md"]}]}, "unknown dimension 'taste'"),
            ({"routes": [{"when": {"colour": "pink"}, "files": ["notes/red.md"]}]}, "'pink' is not declared"),
            ({"routes": [{"when": {"colour": 3}, "files": ["notes/red.md"]}]}, "must be strings"),
        ]
        for changes, fragment in cases:
            errors, _ = self.check(self.wine(**changes), self.wine_files(), name="wine")
            self.assert_has(errors, fragment)
        table = self.wine()
        del table["always"]
        self.assert_has(self.check(table, self.wine_files())[0], "\"always\" is required")

    def test_route_that_can_never_match(self):
        for when in ({"colour": []}, {"colour": "pink"}, {"colour": ["pink", "blue"]}, {"taste": "dry"}):
            routes = WINE["routes"] + [{"when": when, "files": ["notes/red.md"]}]
            errors, _ = self.check(self.wine(routes=routes), self.wine_files())
            self.assert_has(errors, "routes[2] can never match")
        routes = WINE["routes"] + [{"when": {"colour": ["red", "pink"]}, "files": ["notes/red.md"]}]
        errors, _ = self.check(self.wine(routes=routes), self.wine_files())
        self.assert_has(errors, "'pink' is not declared")
        self.assertFalse(any("can never match" in e for e in errors))

    def test_missing_file(self):
        files = self.wine_files()
        del files["notes/white.md"]
        self.assert_has(self.check(WINE, files)[0], "notes/white.md: file does not exist")

    def test_missing_title(self):
        for text in ("no title\n", "## second level\n", "#\n", ""):
            files = dict(self.wine_files(), **{"notes/red.md": text})
            self.assert_has(self.check(WINE, files)[0], "notes/red.md: first line must be a '# ' title")

    def test_max_lines(self):
        files = dict(self.wine_files(), **{"notes/red.md": body("red", 41)})
        self.assert_has(self.check(WINE, files)[0], "notes/red.md: 41 lines, max_lines is 40")
        files["notes/red.md"] = body("red", 40)
        self.assertEqual(self.check(WINE, files)[0], [])
        self.assert_has(self.check(self.wine(max_lines=10), dict(files, **{"notes/red.md": body("red", 11)}))[0],
                        "11 lines, max_lines is 10")
        self.assert_has(self.check(self.wine(max_lines=60), self.wine_files())[1], "above the conventional 40")

    def test_skill_md(self):
        self.assert_has(self.check(WINE, self.wine_files(), skill_md_lines=41)[0], "SKILL.md has 41 lines")
        self.assertEqual(self.check(WINE, self.wine_files(), skill_md_lines=40)[0], [])
        skill_dir = write_skill(self.root, WINE, self.wine_files())
        (skill_dir / "SKILL.md").unlink()
        self.assert_has(relay.check_skill(skill_dir)[0], "SKILL.md is missing")

    def test_orphans(self):
        files = dict(self.wine_files(), **{"notes/rose.md": body("rose"), "notes/deep/old.md": body("old"),
                                           "drafts/idea.md": body("idea"), "README.md": body("readme")})
        errors, _ = self.check(WINE, files)
        self.assert_has(errors, "orphan: notes/rose.md")
        self.assert_has(errors, "orphan: notes/deep/old.md")
        self.assertEqual(len(errors), 2)  # drafts/ and the skill root are not routed folders

    def test_orphans_in_skill_root_when_root_is_routed(self):
        table = self.wine(always=["intro.md"])
        files = dict(self.wine_files(), **{"intro.md": body("intro"), "stray.md": body("stray")})
        errors, _ = self.check(table, files)
        self.assertEqual(errors, ["orphan: stray.md is in a routed folder but no route or \"always\" reaches it"])

    def test_unused_value_is_a_warning(self):
        dims = {"colour": {"red": "r", "white": "w", "orange": "o"}, "age": {"young": "y"}}
        errors, warnings = self.check(self.wine(dimensions=dims), self.wine_files())
        self.assertEqual(errors, [])
        self.assert_has(warnings, "unused value: colour=orange")
        self.assert_has(warnings, "unused value: age=young")
        self.assertEqual(self.run_cli("check")[0], 0)
        self.assertEqual(self.run_cli("check", "--strict")[0], 1)

    def test_other_warnings(self):
        routes = WINE["routes"] + [{"when": {"colour": "red"}, "files": ["notes/red.md"], "note": "x"}]
        table = self.wine(routes=routes, always=["notes/white.md"], extra=1)
        routes.append({"when": {}, "files": ["notes/white.md"]})
        _, warnings = self.check(table, self.wine_files())
        for fragment in ("unknown top-level key 'extra'", "routes[2]: unknown key 'note'",
                         "same \"when\" as routes[0]", "every file is already in \"always\""):
            self.assert_has(warnings, fragment)

    def test_check_named_skill_and_exit_codes(self):
        self.fixtures()
        (self.root / "wine" / "notes" / "red.md").write_text("untitled\n")
        self.assertEqual(self.run_cli("check", "cooking")[0], 0)
        code, out, _ = self.run_cli("check", "wine")
        self.assertEqual(code, 1)
        self.assertIn("ERROR wine: notes/red.md", out)
        self.assertEqual(self.run_cli("check")[0], 1)
        self.assertEqual(self.run_cli("check", "nope")[0], 2)


class SourceTests(unittest.TestCase):
    def test_parses_as_python_3_10(self):
        for path in (SCRIPT, Path(__file__)):
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 10))

    def test_only_standard_library(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split(".")[0])
        self.assertLessEqual(names, {"argparse", "hashlib", "json", "os", "re", "sys", "pathlib"})

    def test_skill_documents_fit(self):
        skill = SCRIPT.parent.parent
        for name in ("SKILL.md", "contract.md", "classify.md"):
            self.assertLessEqual(len((skill / name).read_text(encoding="utf-8").splitlines()), 40, name)
        self.assertFalse((skill / "routing.json").exists())


if __name__ == "__main__":
    unittest.main()
