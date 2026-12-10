#!/usr/bin/env python3
"""relay: select and assemble micro-skill files from routing tables.

A skill takes part by shipping <skill-dir>/routing.json (see ../contract.md).
The relay discovers every */routing.json under the skill roots and, given a
descriptor (dimension=value pairs), returns exactly the files the table routes
to. Selection is a table lookup; no model judgement is involved.

Python 3.10, standard library only.

Subcommands
  list                          registered skills and their descriptions
  describe <skill> [--json]     dimensions, values and definitions
  resolve  <skill> dim=value[,value2] ... [+ <skill2> dim=value ...]
           [--format text|json] [--files-only] [--from FILE|-]
  explain  <skill> dim=value ...   which routes matched, which did not, why
  check    [<skill> ...] [--strict]   validate tables and routed files
  schema   [<skill> ...] [--output]   JSON Schema of a descriptor, or of the
                                      classifier output (--output)

Skill roots, first match wins: every --root (repeatable); else the
RELAY_SKILL_ROOTS environment variable (os.pathsep separated); else
~/.claude/skills, then ./.claude/skills when that directory exists, then
the folder that holds the relay skill itself.

Exit codes
  0  success (check: no errors; warnings allowed unless --strict)
  1  check found errors (or warnings under --strict)
  2  bad request: usage error, unknown skill, unknown dimension or value
  3  broken skill: invalid routing.json, or a delivered file is missing,
     untitled or longer than max_lines
  4  the classifier output given to --from says "unclassifiable"
"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

CONTRACT = 1
DEFAULT_MAX_LINES = 40
SKILL_MD_MAX_LINES = 40
ENV_ROOTS = "RELAY_SKILL_ROOTS"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
TOP_KEYS = {"skill", "contract", "description", "dimensions", "always", "routes", "max_lines", "paired"}
ROUTE_KEYS = {"when", "files"}

EXIT_OK, EXIT_CHECK, EXIT_REQUEST, EXIT_BROKEN, EXIT_UNCLASSIFIABLE = 0, 1, 2, 3, 4


class RelayError(Exception):
    """An error with the exit code it maps to."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def request_error(message):
    return RelayError(message, EXIT_REQUEST)


def broken_error(message):
    return RelayError(message, EXIT_BROKEN)


# --------------------------------------------------------------------------
# Discovery and loading
# --------------------------------------------------------------------------

def skill_roots(cli_roots=None, env=None, cwd=None):
    """Ordered list of skill root directories."""
    env = os.environ if env is None else env
    if cli_roots:
        return [Path(r).expanduser() for r in cli_roots]
    from_env = env.get(ENV_ROOTS, "")
    if from_env.strip():
        return [Path(r).expanduser() for r in from_env.split(os.pathsep) if r.strip()]
    roots = [Path.home() / ".claude" / "skills"]
    local = Path(cwd or os.getcwd()) / ".claude" / "skills"
    if local.is_dir() and local.resolve() != roots[0].resolve():
        roots.append(local)
    # the folder holding the relay itself, so skills installed side by side elsewhere are found
    beside = Path(__file__).resolve().parents[2]
    if beside.is_dir() and all(beside != r.resolve() for r in roots if r.exists()):
        roots.append(beside)
    return roots


def discover(roots):
    """Return ({skill name: skill dir}, [(name, shadowed dir, winning dir)])."""
    found, shadowed = {}, []
    for root in roots:
        if not root.is_dir():
            continue
        for table in sorted(root.glob("*/routing.json")):
            name = table.parent.name
            if name in found:
                shadowed.append((name, table.parent, found[name]))
            else:
                found[name] = table.parent
    return found, shadowed


def load_table(skill_dir):
    """Parse routing.json. Raises RelayError(3) when it is not a JSON object."""
    path = Path(skill_dir) / "routing.json"
    try:
        with open(path, encoding="utf-8") as handle:
            table = json.load(handle)
    except (OSError, UnicodeDecodeError) as exc:
        raise broken_error("%s: cannot read: %s" % (path, exc))
    except json.JSONDecodeError as exc:
        raise broken_error("%s: invalid JSON: %s" % (path, exc))
    if not isinstance(table, dict):
        raise broken_error("%s: top level must be a JSON object" % path)
    return table


def _is_name(value):
    return isinstance(value, str) and bool(NAME_RE.match(value))


def _path_problem(rel):
    """Why a routed path is not acceptable, or None."""
    if not isinstance(rel, str) or not rel:
        return "must be a non-empty string"
    if "\\" in rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return "must be relative, with forward slashes"
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "must not contain empty, '.' or '..' segments"
    if not rel.endswith(".md"):
        return "must be a markdown file (.md)"
    if rel in ("SKILL.md",):
        return "SKILL.md is not routed content"
    return None


def when_values(value):
    """A route's `when` value as a list (a bare string is a one-item list)."""
    return list(value) if isinstance(value, list) else [value]


def validate_table(table, dir_name):
    """Structural validation. Returns (errors, warnings) as lists of strings."""
    errors, warnings = [], []
    for key in sorted(set(table) - TOP_KEYS):
        warnings.append("unknown top-level key %r (ignored)" % key)

    if table.get("skill") != dir_name:
        errors.append("\"skill\" is %r but the directory is %r" % (table.get("skill"), dir_name))
    if table.get("contract") != CONTRACT or isinstance(table.get("contract"), bool):
        errors.append("\"contract\" must be %d, got %r" % (CONTRACT, table.get("contract")))
    desc = table.get("description")
    if not isinstance(desc, str) or not desc.strip() or "\n" in desc.strip():
        errors.append("\"description\" must be a non-empty one-line string")

    max_lines = table.get("max_lines", DEFAULT_MAX_LINES)
    if isinstance(max_lines, bool) or not isinstance(max_lines, int) or max_lines < 1:
        errors.append("\"max_lines\" must be a positive integer, got %r" % (max_lines,))
    elif max_lines > DEFAULT_MAX_LINES:
        warnings.append("\"max_lines\" is %d, above the conventional %d" % (max_lines, DEFAULT_MAX_LINES))

    dims = table.get("dimensions")
    dims_ok = isinstance(dims, dict)
    if not dims_ok:
        errors.append("\"dimensions\" must be an object")
        dims = {}
    for dim, values in dims.items():
        if not _is_name(dim):
            errors.append("dimension name %r must match %s" % (dim, NAME_RE.pattern))
        if not isinstance(values, dict) or not values:
            errors.append("dimension %r must be a non-empty object of value: definition" % dim)
            continue
        for value, definition in values.items():
            if not _is_name(value):
                errors.append("value %r of dimension %r must match %s" % (value, dim, NAME_RE.pattern))
            if not isinstance(definition, str) or not definition.strip() or "\n" in definition.strip():
                errors.append("definition of %s=%s must be a non-empty one-line string" % (dim, value))

    def check_files(files, where):
        if not isinstance(files, list):
            errors.append("%s must be a list of relative paths" % where)
            return
        seen = set()
        for rel in files:
            problem = _path_problem(rel)
            if problem:
                errors.append("%s: path %r %s" % (where, rel, problem))
            elif rel in seen:
                warnings.append("%s: path %r listed twice" % (where, rel))
            seen.add(rel if isinstance(rel, str) else repr(rel))

    if "always" not in table:
        errors.append("\"always\" is required (use [] when there is none)")
    else:
        check_files(table["always"], "always")

    routes = table.get("routes")
    if not isinstance(routes, list):
        errors.append("\"routes\" must be a list")
        routes = []
    always = set(f for f in table.get("always", []) if isinstance(f, str)) if isinstance(table.get("always"), list) else set()
    seen_when = {}
    for i, route in enumerate(routes):
        where = "routes[%d]" % i
        if not isinstance(route, dict):
            errors.append("%s must be an object" % where)
            continue
        for key in sorted(set(route) - ROUTE_KEYS):
            warnings.append("%s: unknown key %r (ignored)" % (where, key))
        when = route.get("when")
        if not isinstance(when, dict):
            errors.append("%s: \"when\" must be an object (use {} to match always)" % where)
            when = {}
        never = []
        for dim, raw in when.items():
            if dims_ok and dim not in dims:
                errors.append("%s: unknown dimension %r" % (where, dim))
                never.append("dimension %r is not declared" % dim)
                continue
            values = when_values(raw)
            if not values:
                errors.append("%s: empty value list for %r" % (where, dim))
                never.append("%r has an empty value list" % dim)
                continue
            if any(not isinstance(v, str) for v in values):
                errors.append("%s: values of %r must be strings" % (where, dim))
                continue
            if len(set(values)) != len(values):
                warnings.append("%s: repeated value for %r" % (where, dim))
            declared = dims.get(dim) if isinstance(dims.get(dim), dict) else {}
            unknown = [v for v in values if v not in declared]
            for value in unknown:
                errors.append("%s: value %r is not declared for dimension %r" % (where, value, dim))
            if len(unknown) == len(values):
                never.append("no declared value of %r is listed" % dim)
        if never:
            errors.append("%s can never match: %s" % (where, "; ".join(never)))
        files = route.get("files")
        check_files(files, "%s.files" % where)
        if isinstance(files, list):
            if not files:
                errors.append("%s: \"files\" is empty, the route delivers nothing" % where)
            elif all(isinstance(f, str) and f in always for f in files):
                warnings.append("%s: every file is already in \"always\"" % where)
        try:
            key = json.dumps({d: sorted(when_values(v)) for d, v in when.items()}, sort_keys=True)
        except TypeError:
            key = None
        if key is not None:
            if key in seen_when:
                warnings.append("%s: same \"when\" as routes[%d]; merge them" % (where, seen_when[key]))
            else:
                seen_when[key] = i
    return errors, warnings


def load_valid_table(skill_dir):
    """Load a table and refuse to use it when it is structurally invalid."""
    table = load_table(skill_dir)
    errors, _ = validate_table(table, Path(skill_dir).name)
    if errors:
        raise broken_error("%s/routing.json is invalid (run `relay.py check %s`):\n  %s"
                           % (skill_dir, Path(skill_dir).name, "\n  ".join(errors)))
    return table


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------

def normalize_descriptor(descriptor):
    """{dim: value | [values]} -> {dim: [values]}, order kept, repeats dropped."""
    if not isinstance(descriptor, dict):
        raise request_error("a descriptor must be an object of dimension: value(s)")
    normal = {}
    for dim, raw in descriptor.items():
        values = raw if isinstance(raw, list) else [raw]
        if not values or any(not isinstance(v, str) or not v for v in values):
            raise request_error("dimension %r needs a value or a non-empty list of values, got %r" % (dim, raw))
        normal[dim] = list(dict.fromkeys(values))
    return normal


def compact_descriptor(descriptor):
    """{dim: [values]} -> {dim: value} for one value, {dim: [values]} for several."""
    return {dim: values[0] if len(values) == 1 else list(values) for dim, values in descriptor.items()}


def validate_descriptor(table, descriptor):
    """Raise RelayError(2) for an unknown dimension or undeclared value."""
    dims = table["dimensions"]
    name = table["skill"]
    for dim, values in descriptor.items():
        if dim not in dims:
            raise request_error("skill %r has no dimension %r (dimensions: %s)"
                                % (name, dim, ", ".join(dims) or "none"))
        for value in values:
            if value not in dims[dim]:
                raise request_error("skill %r: %r is not a declared value of %r (values: %s)"
                                    % (name, value, dim, ", ".join(dims[dim])))


def route_verdict(when, descriptor):
    """(matched, reason) for one route against one normalized descriptor.

    A dimension of the descriptor holds a set of values; the route matches on
    it when any of the route's values is in that set.
    """
    if not when:
        return True, "empty when, matches always"
    for dim, raw in when.items():
        values = when_values(raw)
        if dim not in descriptor:
            return False, "descriptor has no %r" % dim
        if not any(v in values for v in descriptor[dim]):
            return False, "%s=%s is not in [%s]" % (dim, ",".join(descriptor[dim]), ", ".join(values))
    return True, "all of: " + ", ".join(
        "%s=%s" % (d, ",".join(v for v in descriptor[d] if v in when_values(when[d]))) for d in when)


def select_files(table, descriptor):
    """`always`, then every matching route in table order, first occurrence kept."""
    ordered, seen = [], set()
    groups = [table["always"]]
    groups += [r["files"] for r in table["routes"] if route_verdict(r["when"], descriptor)[0]]
    for group in groups:
        for rel in group:
            if rel not in seen:
                seen.add(rel)
                ordered.append(rel)
    return ordered


# --------------------------------------------------------------------------
# Files, hashing, rendering
# --------------------------------------------------------------------------

def normalize_text(text):
    """Newlines to LF, no BOM, no trailing blank lines, exactly one final LF."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    return text.rstrip() + "\n"


def file_problems(path, max_lines):
    """Problems of one routed file as a list of strings (empty when fine)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ["file does not exist"], None
    except (OSError, UnicodeDecodeError) as exc:
        return ["cannot read: %s" % exc], None
    text = normalize_text(text)
    lines = text.splitlines()
    problems = []
    if not lines or not lines[0].startswith("# ") or not lines[0][2:].strip():
        problems.append("first line must be a '# ' title")
    if len(lines) > max_lines:
        problems.append("%d lines, max_lines is %d" % (len(lines), max_lines))
    return problems, text


def content_hash(entries):
    """Stable hash of what was delivered: skill, path and text of each file, in order."""
    digest = hashlib.sha256()
    for entry in entries:
        for part in (entry["skill"], entry["path"], entry["text"]):
            digest.update(part.encode("utf-8"))
            digest.update(b"\x00")
    return digest.hexdigest()[:16]


def descriptor_label(skill, descriptor):
    pairs = " ".join("%s=%s" % (d, ",".join(v)) for d, v in descriptor.items())
    return (skill + " " + pairs).strip()


def resolve(requests, skills):
    """Assemble the delivery for [(skill, descriptor), ...]. Returns a dict."""
    out_requests, entries, seen = [], [], set()
    for skill, descriptor in requests:
        if skill not in skills:
            raise request_error("unknown skill %r (registered: %s)"
                                % (skill, ", ".join(sorted(skills)) or "none"))
        skill_dir = skills[skill]
        table = load_valid_table(skill_dir)
        descriptor = normalize_descriptor(descriptor)
        validate_descriptor(table, descriptor)
        max_lines = table.get("max_lines", DEFAULT_MAX_LINES)
        files = select_files(table, descriptor)
        out_requests.append({"skill": skill, "descriptor": compact_descriptor(descriptor), "files": files})
        for rel in files:
            if (skill, rel) in seen:
                continue
            seen.add((skill, rel))
            path = Path(skill_dir) / rel
            problems, text = file_problems(path, max_lines)
            if problems:
                raise broken_error("%s: %s (run `relay.py check %s`)" % (path, "; ".join(problems), skill))
            entries.append({"skill": skill, "path": rel, "abs_path": str(path),
                            "lines": len(text.splitlines()), "text": text})
    return {
        "contract": CONTRACT,
        "requests": out_requests,
        "files": entries,
        "file_count": len(entries),
        "total_lines": sum(e["lines"] for e in entries),
        "hash": content_hash(entries),
    }


def render_text(result):
    chunks = []
    for entry in result["files"]:
        chunks.append("===== relay: %s / %s =====\n%s" % (entry["skill"], entry["path"], entry["text"]))
    label = "; ".join(descriptor_label(r["skill"], normalize_descriptor(r["descriptor"]))
                      for r in result["requests"])
    chunks.append("===== relay manifest: files=%d lines=%d hash=%s request=[%s] ====="
                  % (result["file_count"], result["total_lines"], result["hash"], label))
    return "\n".join(chunks) + "\n"


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------

def check_skill(skill_dir):
    """Full validation of one registered skill. Returns (errors, warnings)."""
    skill_dir = Path(skill_dir)
    try:
        table = load_table(skill_dir)
    except RelayError as exc:
        return [str(exc)], []
    errors, warnings = validate_table(table, skill_dir.name)

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        errors.append("SKILL.md is missing")
    else:
        count = len(skill_md.read_text(encoding="utf-8", errors="replace").splitlines())
        if count > SKILL_MD_MAX_LINES:
            errors.append("SKILL.md has %d lines, the limit is %d" % (count, SKILL_MD_MAX_LINES))

    max_lines = table.get("max_lines", DEFAULT_MAX_LINES)
    if isinstance(max_lines, bool) or not isinstance(max_lines, int) or max_lines < 1:
        max_lines = DEFAULT_MAX_LINES

    referenced = []
    groups = [table.get("always")] + [r.get("files") for r in table.get("routes") or [] if isinstance(r, dict)] \
        if isinstance(table.get("routes"), list) else [table.get("always")]
    for group in groups:
        for rel in group if isinstance(group, list) else []:
            if _path_problem(rel) is None and rel not in referenced:
                referenced.append(rel)
    for rel in referenced:
        problems, _ = file_problems(skill_dir / rel, max_lines)
        for problem in problems:
            errors.append("%s: %s" % (rel, problem))

    # Orphans: markdown under a routed folder that no route and no `always` reaches.
    reachable = set(referenced)
    folders = sorted(set(str(Path(rel).parent).replace(os.sep, "/") for rel in referenced))
    orphans = set()
    for folder in folders:
        if folder == ".":
            candidates = [p for p in skill_dir.glob("*.md") if p.name != "SKILL.md"]
        else:
            candidates = (skill_dir / folder).rglob("*.md")
        for path in candidates:
            rel = path.relative_to(skill_dir).as_posix()
            if path.is_file() and rel not in reachable:
                orphans.add(rel)
    for rel in sorted(orphans):
        errors.append("orphan: %s is in a routed folder but no route or \"always\" reaches it" % rel)

    # Unused dimension values: declared, but no route mentions them.
    dims = table.get("dimensions") if isinstance(table.get("dimensions"), dict) else {}
    used = {}
    for route in table.get("routes") if isinstance(table.get("routes"), list) else []:
        when = route.get("when") if isinstance(route, dict) else None
        for dim, raw in (when.items() if isinstance(when, dict) else []):
            used.setdefault(dim, set()).update(v for v in when_values(raw) if isinstance(v, str))
    # A value the paired skill's routes use is in use: both skills take the same descriptors.
    paired = table.get("paired")
    if isinstance(paired, str) and (skill_dir.parent / paired / "routing.json").is_file():
        try:
            other = json.loads((skill_dir.parent / paired / "routing.json").read_text(encoding="utf-8"))
        except ValueError:
            other = {}
        for route in other.get("routes") or []:
            for dim, raw in ((route.get("when") or {}).items() if isinstance(route, dict) else []):
                used.setdefault(dim, set()).update(v for v in when_values(raw) if isinstance(v, str))
    for dim, values in dims.items():
        for value in values if isinstance(values, dict) else []:
            if value not in used.get(dim, set()):
                warnings.append("unused value: %s=%s is declared but no route uses it" % (dim, value))
    return errors, warnings


# --------------------------------------------------------------------------
# schema
# --------------------------------------------------------------------------

def descriptor_schema(table):
    """JSON Schema of one skill's descriptor, enums built from its table."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "%s descriptor" % table["skill"],
        "type": "object",
        "properties": {
            dim: {"description": "; ".join("%s: %s" % (v, d) for v, d in values.items()),
                  "anyOf": [{"type": "string", "enum": list(values)},
                            {"type": "array", "items": {"type": "string", "enum": list(values)},
                             "minItems": 1, "uniqueItems": True}]}
            for dim, values in table["dimensions"].items()
        },
        "additionalProperties": False,
    }


def output_schema(tables):
    """JSON Schema of the classifier output (classify.md) over the given tables."""
    items = []
    for table in tables:
        descriptor = descriptor_schema(table)
        descriptor.pop("$schema")
        descriptor.pop("title")
        items.append({
            "type": "object",
            "properties": {"skill": {"const": table["skill"]}, "descriptor": descriptor},
            "required": ["skill", "descriptor"],
            "additionalProperties": False,
        })
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "relay classifier output",
        "oneOf": [
            {"type": "object",
             "properties": {"requests": {"type": "array", "minItems": 1, "items": {"anyOf": items}}},
             "required": ["requests"], "additionalProperties": False},
            {"type": "object",
             "properties": {"unclassifiable": {"type": "string", "minLength": 1}},
             "required": ["unclassifiable"], "additionalProperties": False},
        ],
    }


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_requests(tokens):
    """['a', 'x=1,2', 'x=3', '+', 'b', 'y=2'] -> [('a', {'x': ['1', '2', '3']}), ('b', {'y': ['2']})]."""
    segments, current = [], []
    for token in tokens:
        if token == "+":
            segments.append(current)
            current = []
        else:
            current.append(token)
    segments.append(current)
    requests = []
    for segment in segments:
        if not segment:
            raise request_error("empty request: expected <skill> [dim=value ...] around each '+'")
        skill, pairs = segment[0], segment[1:]
        if "=" in skill:
            raise request_error("expected a skill name, got %r" % skill)
        descriptor = {}
        for pair in pairs:
            dim, sep, value = pair.partition("=")
            values = value.split(",")
            if not sep or not dim or not all(values):
                raise request_error("expected dim=value or dim=value1,value2, got %r "
                                    "(separate skills with '+')" % pair)
            descriptor.setdefault(dim, []).extend(values)
        requests.append((skill, normalize_descriptor(descriptor)))
    return requests


def requests_from_json(text):
    """Classifier output (classify.md) -> [(skill, descriptor), ...]."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise request_error("--from: invalid JSON: %s" % exc)
    if isinstance(data, dict) and "unclassifiable" in data:
        raise RelayError("unclassifiable: %s" % data["unclassifiable"], EXIT_UNCLASSIFIABLE)
    items = data.get("requests") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise request_error("--from: expected {\"requests\": [{\"skill\", \"descriptor\"}, ...]}")
    requests = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("skill"), str) \
                or not isinstance(item.get("descriptor"), dict):
            raise request_error("--from: each request needs a \"skill\" string and a \"descriptor\" object")
        requests.append((item["skill"], dict(item["descriptor"])))
    return requests


def get_skill(skills, name):
    if name not in skills:
        raise request_error("unknown skill %r (registered: %s)" % (name, ", ".join(sorted(skills)) or "none"))
    return skills[name], load_valid_table(skills[name])


def cmd_list(args, skills, out):
    for name in sorted(skills):
        try:
            desc = load_table(skills[name]).get("description", "")
        except RelayError as exc:
            desc = "(invalid: %s)" % exc
        out.write("%s\t%s\n" % (name, desc))
    if not skills:
        sys.stderr.write("relay: no skill with a routing.json under: %s\n"
                         % ", ".join(str(r) for r in args.resolved_roots))
    return EXIT_OK


def cmd_describe(args, skills, out):
    _, table = get_skill(skills, args.skill)
    if args.json:
        json.dump({"skill": table["skill"], "description": table["description"],
                   "dimensions": table["dimensions"]}, out, indent=2, ensure_ascii=False)
        out.write("\n")
        return EXIT_OK
    out.write("skill: %s\n%s\n" % (table["skill"], table["description"]))
    for dim, values in table["dimensions"].items():
        out.write("\ndimension: %s\n" % dim)
        for value, definition in values.items():
            out.write("  %s: %s\n" % (value, definition))
    return EXIT_OK


def cmd_resolve(args, skills, out):
    if args.source is not None:
        if args.request:
            raise request_error("give either --from or a request on the command line, not both")
        text = sys.stdin.read() if args.source == "-" else Path(args.source).read_text(encoding="utf-8")
        requests = requests_from_json(text)
    else:
        if not args.request:
            raise request_error("resolve needs <skill> [dim=value ...] or --from")
        requests = parse_requests(args.request)
    result = resolve(requests, skills)
    if args.format == "json":
        if args.files_only:
            for entry in result["files"]:
                del entry["text"]
        json.dump(result, out, indent=2, ensure_ascii=False)
        out.write("\n")
    elif args.files_only:
        for entry in result["files"]:
            out.write(entry["abs_path"] + "\n")
    else:
        out.write(render_text(result))
    return EXIT_OK


def cmd_explain(args, skills, out):
    requests = parse_requests(args.request)
    if len(requests) != 1:
        raise request_error("explain takes exactly one skill")
    skill, descriptor = requests[0]
    _, table = get_skill(skills, skill)
    validate_descriptor(table, descriptor)
    out.write("descriptor: %s\n" % descriptor_label(skill, descriptor))
    out.write("always: %s\n" % (", ".join(table["always"]) or "(none)"))
    for i, route in enumerate(table["routes"]):
        matched, reason = route_verdict(route["when"], descriptor)
        out.write("routes[%d] %s  when=%s  (%s)  files: %s\n"
                  % (i, "MATCH" if matched else "skip ", json.dumps(route["when"], ensure_ascii=False),
                     reason, ", ".join(route["files"])))
    out.write("delivered, in order:\n")
    for rel in select_files(table, descriptor):
        out.write("  %s\n" % rel)
    return EXIT_OK


def cmd_check(args, skills, out):
    names = args.skills or sorted(skills)
    for name in names:
        if name not in skills:
            raise request_error("unknown skill %r (registered: %s)" % (name, ", ".join(sorted(skills)) or "none"))
    total_errors = total_warnings = 0
    for name, shadowed_dir, winner in args.shadowed:
        if name in names:
            total_warnings += 1
            out.write("WARN  %s: %s is shadowed by %s\n" % (name, shadowed_dir, winner))
    for name in names:
        errors, warnings = check_skill(skills[name])
        total_errors += len(errors)
        total_warnings += len(warnings)
        for message in errors:
            out.write("ERROR %s: %s\n" % (name, message))
        for message in warnings:
            out.write("WARN  %s: %s\n" % (name, message))
        if not errors and not warnings:
            out.write("ok    %s\n" % name)
    out.write("checked %d skill(s): %d error(s), %d warning(s)\n" % (len(names), total_errors, total_warnings))
    failed = total_errors or (args.strict and total_warnings)
    return EXIT_CHECK if failed else EXIT_OK


def cmd_schema(args, skills, out):
    names = args.skills or sorted(skills)
    if not args.output and len(names) != 1:
        raise request_error("schema takes one skill (or use --output for the classifier output schema)")
    tables = [get_skill(skills, name)[1] for name in names]
    if args.output and not tables:
        raise request_error("no registered skill to build an output schema from")
    schema = output_schema(tables) if args.output else descriptor_schema(tables[0])
    json.dump(schema, out, indent=2, ensure_ascii=False)
    out.write("\n")
    return EXIT_OK


def build_parser():
    def root_option(dest):
        # Separate destinations: a subparser would otherwise reset roots given before the subcommand.
        holder = argparse.ArgumentParser(add_help=False)
        holder.add_argument("--root", action="append", dest=dest, default=[], metavar="DIR",
                            help="skill root to scan for */routing.json (repeatable; overrides %s and the defaults)"
                            % ENV_ROOTS)
        return holder

    common = root_option("root_after")
    parser = argparse.ArgumentParser(prog="relay.py", parents=[root_option("root_before")],
                                     description="Select and assemble micro-skill files from routing tables.",
                                     epilog="Skill roots" + __doc__.split("Skill roots", 1)[1],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list", parents=[common], help="registered skills")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("describe", parents=[common], help="dimensions, values and definitions of a skill")
    p.add_argument("skill")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_describe)

    p = sub.add_parser("resolve", parents=[common], help="assemble the files for one or several descriptors")
    p.add_argument("request", nargs="*", help="<skill> [dim=value ...] [+ <skill2> [dim=value ...]]")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--files-only", action="store_true", help="paths only, no file text")
    p.add_argument("--from", dest="source", metavar="FILE",
                   help="read the classifier output JSON from FILE ('-' for stdin) instead of a request")
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("explain", parents=[common], help="which routes matched and why")
    p.add_argument("request", nargs="+", help="<skill> [dim=value ...]")
    p.set_defaults(func=cmd_explain)

    p = sub.add_parser("check", parents=[common], help="validate routing tables and routed files")
    p.add_argument("skills", nargs="*", metavar="skill")
    p.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("schema", parents=[common], help="JSON Schema of a descriptor or of the classifier output")
    p.add_argument("skills", nargs="*", metavar="skill")
    p.add_argument("--output", action="store_true",
                   help="schema of the whole classifier output over the given skills (all when none given)")
    p.set_defaults(func=cmd_schema)
    return parser


def main(argv=None, out=None):
    out = sys.stdout if out is None else out
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.resolved_roots = skill_roots(args.root_before + args.root_after)
        skills, args.shadowed = discover(args.resolved_roots)
        return args.func(args, skills, out)
    except RelayError as exc:
        sys.stderr.write("relay: %s\n" % exc)
        return exc.code
    except OSError as exc:
        sys.stderr.write("relay: %s\n" % exc)
        return EXIT_REQUEST


if __name__ == "__main__":
    sys.exit(main())
