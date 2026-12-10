"""Project configuration: one JSON file (JSON, so that Python 3.10 reads it
with the standard library).

Which file: --config, else $REVIEW_DESK_CONFIG, else review-desk.local.json
in the current directory, then review-desk.json there, then the same two
beside the code. review-desk.local.json is git-ignored: it holds your own
projects and machine paths; the tracked review-desk.json holds only the
example paper.

    {
      "data_dir": "var/data",
      "projects": {
        "mybook": {
          "title": "My book",
          "latex_root": "/path/to/latex/project",
          "main": "main.tex",
          "pdf": "/path/to/prebuilt.pdf",            optional when a build is configured
          "synctex": "/path/to/main.synctex.gz",     optional, for a prebuilt PDF
          "plan_dir": "/path/to/plans/mybook",       optional
          "hitl": "/path/to/human_in_the_loop.txt",  optional
          "writing_root": "/path/to/project",        optional: the writing workflows' `root`, where
                                                   cited_papers/ is looked for first (grounding.py)
          "build": {                                 optional: SyncTeX-enabled build in a copy
            "work_dir": "var/build/mybook",
            "engine": "lualatex",                  pdflatex (default), xelatex or lualatex
                                                   (ENGINES); the settings panel (gear) sets it
                                                   (set_engine): LuaLaTeX gives warm passes and
                                                   the edited-part compile levels
            "commands": "auto",                    or a list of commands; "auto" runs
                                                   latexmk when it is installed and
                                                   reviewdesk/texbuild.py when not
            "path": ["/path/to/tex/bin"],          optional: prepended to PATH; default:
                                                   the TeX already on PATH
            "env": {"OSFONTDIR": "/path/to/fonts"},
            "marks": true                          optional: false builds without the desk's
                                                   position marks (bundle.run_build)
          },
          "writing": {                               optional: the Goal tab's Write paragraph
            "scripts": "/path/to/wf",              the folder of the built writing-loop scripts
                                                   (write-paragraph.js)
            "genre": "thesis",                     the loops' genre arg
            "bib": ["/path/to/refs.bib"],          optional: the loops' bib arg
            "terms": "/path/to/terms.md",          optional: the loops' termsFile arg (the
                                                   names every object must keep)
            "verbatim_gate": "/path/to/gate.sh",   optional: the loops' verbatimGate arg, the
                                                   script that flags text copied from the papers
            "papers": "/path/to/papers"            optional: the loops' papers arg (the gate's
                                                   folder of paper PDFs)
          },                                       (its root is writing_root, plansDir plan_dir,
                                                   texRoot latex_root, each with links resolved)
          "plan_sync": {},                           optional: plan sync after saves, commits and
                                                   publish (plansync.py has its keys)
          "agent": {                                 optional: Claude answers @claude requests
            "cwd": "/path/to/repo",                (agent.py has all its keys)
            "max_sessions": 4,                     optional: Claude sessions run at once (default 4)
            "idle_minutes": 20,                    optional: a session that shows no progress this
                                                   long (no event of its own, its workflows' or
                                                   background agents') is stopped (default 20)
            "timeout_minutes": 480,                optional: a session's hard cap, however active
                                                   (default 480)
            "models": {"opus": "opus",             optional: mention -> claude --model value;
                       "fable": "fable"}           these two are built in, @claude asks
          }                                        the default model (no --model)
        }
      }
    }

The desk writes one key of this file: a project's build.engine, from the
settings panel (Config.set_engine); the rest of the file stays byte for byte.

Relative paths are relative to the config file. Only `publish` needs the
project entries (and `serve`, for saving into the project's working tree,
Commit, and the Compile button, which runs `publish`); the other commands
need only the data directory.
"""
import json
import os
import tempfile

ENV_CONFIG = "REVIEW_DESK_CONFIG"
ENV_DATA = "REVIEW_DESK_DATA"
DEFAULT_NAME = "review-desk.json"
LOCAL_NAME = "review-desk.local.json"
ENGINES = ("pdflatex", "xelatex", "lualatex")   # build.engine; the first is the default


class ConfigError(Exception):
    pass


def find(explicit=None):
    if explicit:
        return explicit
    if os.environ.get(ENV_CONFIG):
        return os.environ[ENV_CONFIG]
    code = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for directory in (os.getcwd(), code):
        for name in (LOCAL_NAME, DEFAULT_NAME):
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                return path
    return None


class Config:
    def __init__(self, path=None, data_dir=None):
        self.path = find(path)
        self.raw = {}
        self.base = os.getcwd()
        if self.path:
            if not os.path.isfile(self.path):
                raise ConfigError("no config file at {}".format(self.path))
            with open(self.path, encoding="utf-8") as handle:
                try:
                    self.raw = json.load(handle)
                except ValueError as error:
                    raise ConfigError("{}: {}".format(self.path, error))
            self.base = os.path.dirname(os.path.abspath(self.path))
        chosen = data_dir or os.environ.get(ENV_DATA)
        if chosen:
            self.data_dir = os.path.abspath(os.path.expanduser(chosen))
        elif self.raw.get("data_dir"):
            self.data_dir = self.resolve(self.raw["data_dir"])
        else:
            raise ConfigError("no data directory: pass --data, set {} or put data_dir in {}".format(
                ENV_DATA, DEFAULT_NAME))

    def resolve(self, path):
        return os.path.normpath(os.path.join(self.base, os.path.expanduser(path)))

    def project(self, name):
        projects = self.raw.get("projects", {})
        if name not in projects:
            raise ConfigError("project '{}' is not in {} (known: {})".format(
                name, self.path or "the config", ", ".join(sorted(projects)) or "none"))
        entry = dict(projects[name])
        for key in ("latex_root", "pdf", "synctex", "plan_dir", "hitl", "writing_root"):
            if entry.get(key):
                entry[key] = self.resolve(entry[key])
        if entry.get("writing"):
            writing = dict(entry["writing"])
            if writing.get("scripts"):
                writing["scripts"] = self.resolve(writing["scripts"])
            writing["bib"] = [self.resolve(b) for b in writing.get("bib") or []]
            entry["writing"] = writing
        if entry.get("build"):
            build = dict(entry["build"])
            build["work_dir"] = self.resolve(build.get("work_dir") or os.path.join("var", "build", name))
            build["path"] = [self.resolve(p) for p in build.get("path", [])]
            build["env"] = {k: (self.resolve(v) if str(v).startswith((".", "~", "/")) else str(v))
                            for k, v in build.get("env", {}).items()}
            entry["build"] = build
        for key in ("latex_root", "main"):
            if not entry.get(key):
                raise ConfigError("project '{}' needs '{}'".format(name, key))
        entry["id"] = name
        return entry

    def engine(self, name):
        """The project's build engine (ENGINES), or None when it has no build."""
        build = self.project(name).get("build")
        return build.get("engine", ENGINES[0]) if build else None

    def set_engine(self, name, engine):
        """Set the project's build.engine in the config file and reread the file (self.raw).
        Only the engine's value changes in the text (or the key is added first in its build
        object); the result is checked to parse as the file with that one change. Written
        through a temporary file and a rename, so a build that reads the file meanwhile reads
        the old engine or the new one. The caller keeps two writes apart (compile.Builds)."""
        if engine not in ENGINES:
            raise ConfigError("unknown engine {!r}; one of {}".format(engine, ", ".join(ENGINES)))
        if not self.path:
            raise ConfigError("the desk was started without a config file")
        path = os.path.realpath(self.path)   # a linked config: its target is rewritten
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ConfigError("{}: {}".format(self.path, error))
        build = ((data.get("projects") or {}).get(name) or {}).get("build")
        if not isinstance(build, dict) or not build:   # as project() reads it: an empty build is none
            raise ConfigError("project '{}' has no build in {}".format(name, self.path))
        span = _value_span(text, ("projects", name, "build", "engine"))
        if span:
            new_text = text[:span[0]] + json.dumps(engine) + text[span[1]:]
        else:   # no engine key yet: first in the build object
            start = _value_span(text, ("projects", name, "build"))[0] + 1
            new_text = text[:start] + '"engine": {}, '.format(json.dumps(engine)) + text[start:]
        build["engine"] = engine
        if json.loads(new_text) != data:
            raise ConfigError("{}: could not change build.engine of '{}' alone".format(self.path, name))
        directory = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(new_text)
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        self.raw = data


def _value_span(text, keys):
    """(start, end) of the value at object keys `keys` in the JSON `text`, or None when a key
    is missing; a key given twice: its last value (the one json.loads keeps)."""
    decoder = json.JSONDecoder()
    ws = json.decoder.WHITESPACE

    def skip(i):
        return ws.match(text, i).end()

    start = skip(0)
    for key in keys:
        if text[start:start + 1] != "{":
            return None
        i, found = skip(start + 1), None
        if text[i] == "}":
            return None
        while True:
            name, i = json.decoder.scanstring(text, i + 1)
            i = skip(skip(i) + 1)   # past the colon
            end = decoder.raw_decode(text, i)[1]
            if name == key:
                found = i
            i = skip(end)
            if text[i] == "}":
                break
            i = skip(i + 1)   # past the comma
        if found is None:
            return None
        start = found
    return start, decoder.raw_decode(text, start)[1]
