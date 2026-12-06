"""The page's Compile button: rebuild the PDF and SyncTeX index from the
project's working tree (where the desk's saves go) in the background.

A build is `review-desk publish PROJECT` run as a child
process, so the server keeps answering while TeX runs and the build's memory
goes away with the child. One build at a time: the server keeps a single
slot, and bundle.publish holds a lock file in the data directory, so a CLI
publish or a second server waits for the running one too. The build copies
the LaTeX root into its build directory; it never writes into the project.

Each build leaves <data>/builds/<project>/<id>.log (the publish output) and
<data>/builds/<project>/last.json (its status, for the page and after a
restart).

When the desk starts and after each build (but a build of bundle.PASS_LEVELS that ran
as one: its copy and both servers are then as the next builds need them), `review-desk warm` runs in the
background (bundle.warm, output in <data>/builds/<project>/warm.log): it has the
warm LuaLaTeX servers of the project's next builds ready, so no compile waits
for one to start.
"""
import os
import re
import subprocess
import sys
import threading
import time

from . import bundle, config as config_mod, texfork, util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(ROOT, "review-desk")
TAIL_LINES = 40
KEEP_LOGS = 10
ERROR_LINE = re.compile(r"^(! .*|.*:\d+: .*|.*(?:Error|error):.*)$")
# bundle.run_build's line when a build at a level of bundle.PASS_LEVELS turns into a full one
FULL_INSTEAD = re.compile(r"^publish: (?:%s): (.*); running the full build instead$" % "|".join(
    re.escape(n) for n in bundle.LEVEL_NAMES.values()), re.M)
# bundle.run_build's line when an alone build turns into a part build
PART_INSTEAD = re.compile(r"^publish: edited part alone: (.*); running the edited part only instead$", re.M)
# bundle.run_build's line when the build with marks failed and runs again without them
MARKS_DROPPED = re.compile(r"^publish: marks dropped: (.*); building again without marks$", re.M)


def full_build_reason(path, line=FULL_INSTEAD):
    """Why a part build became a full build, from its publish log; None if it did
    not. `line`: MARKS_DROPPED for why the marks were dropped."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            m = line.search(handle.read(256 * 1024))
    except OSError:
        return None
    return m.group(1) if m else None


class BuildError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status


def tail(path, lines=TAIL_LINES):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def latex_errors(path, limit=20):
    """Error lines of a TeX log (`! ...` and file:line: lines), first ones first."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            found = [line.rstrip() for line in handle if ERROR_LINE.match(line.rstrip())]
    except OSError:
        return []
    out = []
    for line in found:
        if line not in out:
            out.append(line)
    return out[:limit]


class Builds:
    def __init__(self, data_dir, config=None):
        self.data_dir = data_dir
        self.config = config
        self.lock = threading.Lock()
        self.running = None          # the status dict of the build in progress
        self.last = {}               # project -> status of its latest build

    def _dir(self, project):
        return os.path.join(self.data_dir, "builds", util.safe_name(project))

    def _project(self, project):
        if not self.config or not self.config.path:
            raise BuildError(400, "the server was started without a project config, so it cannot build")
        try:
            entry = self.config.project(project)
        except Exception:
            raise BuildError(404, "project '{}' is not in the config".format(project))
        if not entry.get("build"):
            raise BuildError(400, "no build is configured for '{}' (it uses a prebuilt PDF)".format(project))
        return entry

    def can_build(self, project):
        try:
            self._project(project)
            return True
        except BuildError:
            return False

    @staticmethod
    def view(status):
        if not status:
            return None
        out = dict(status)
        out.pop("_proc", None)
        if out.get("state") == "running":
            out["elapsed"] = round(time.time() - out["started_at"], 1)
        return out

    def status(self, project):
        """-> {"build": this project's latest build, "other": a build of another project in progress}"""
        with self.lock:
            running = self.running
            build = running if running and running["project"] == project else self.last.get(project)
        if build is None:
            build = util.read_json(os.path.join(self._dir(project), "last.json"))
            if build and build.get("state") == "running":     # the server stopped during that build
                build = dict(build, state="interrupted", message="the server stopped during this build")
        other = running if running and running["project"] != project else None
        if build and build.get("state") == "running" and build.get("level") in bundle.PASS_LEVELS:
            # the fallback is the publish log's first lines: shown while the long build runs
            log = os.path.join(self._dir(project), build["log"])
            for key, line in (("full_build", FULL_INSTEAD), ("part_build", PART_INSTEAD)):
                reason = build.get(key) or full_build_reason(log, line)
                if reason:
                    build[key] = reason
        return {"build": self.view(build), "other": self.view(other), "can_build": self.can_build(project)}

    def start(self, project, user, level="normal"):
        """Start a build at compile `level` (bundle.LEVELS, bundle.run_build), or return the
        one in progress. -> (status, started)"""
        entry = self._project(project)
        if level not in bundle.LEVELS:
            raise BuildError(400, "unknown compile level {!r}; one of {}".format(level, ", ".join(bundle.LEVELS)))
        with self.lock:
            if self.running:
                return self.view(self.running), False
            if not util.lock_is_free(bundle.build_lock_path(self.data_dir)):
                raise BuildError(409, "another build (from the command line or another server) is running; try again later")
            directory = self._dir(project)
            os.makedirs(directory, exist_ok=True)
            build_id = util.new_id("b")
            log_path = os.path.join(directory, build_id + ".log")
            proc = self._child(["publish", project, "--level", level], log_path)
            status = {"id": build_id, "project": project, "level": level, "state": "running", "user": user.name, "user_id": user.id,
                      "started": util.now(), "started_at": time.time(), "log": os.path.basename(log_path),
                      "build_log": os.path.join(entry["build"]["work_dir"], "build.log"),
                      "_proc": proc}
            self.running = status
            util.write_json(os.path.join(directory, "last.json"), self.view(status))
        threading.Thread(target=self._wait, args=(status, log_path), daemon=True).start()
        return self.view(status), True

    def set_engine(self, project, engine):
        """Set the project's LaTeX engine (config.Config.set_engine), for its next build. Not
        while a build runs (409), so no build mixes engines; the slot's lock keeps a build of
        this server from starting meanwhile, and a publish from a shell reads the config file
        once, before or after its atomic rename. Leaving LuaLaTeX stops the project's warm
        servers (texfork.py), which no build would use; choosing it warms them (warm()).
        -> the engine now"""
        entry = self._project(project)
        if engine not in config_mod.ENGINES:
            raise BuildError(400, "unknown engine {!r}; one of {}".format(engine, ", ".join(config_mod.ENGINES)))
        was = entry["build"].get("engine", config_mod.ENGINES[0])
        with self.lock:
            if self.running or not util.lock_is_free(bundle.build_lock_path(self.data_dir)):
                raise BuildError(409, "a build is running; change the engine when it has finished")
            try:
                self.config.set_engine(project, engine)
            except config_mod.ConfigError as error:
                raise BuildError(400, str(error))
        if was == "lualatex" and engine != "lualatex":
            for directory in ("src", bundle.PART_DIR):
                texfork.stop(os.path.join(entry["build"]["work_dir"], directory))
        if engine != was:
            self.warm(project)
        return engine

    def _child(self, args, log_path):
        """`review-desk ARGS` as a child process of its own session, its output to `log_path`."""
        command = [sys.executable, LAUNCHER, "--config", os.path.abspath(self.config.path), "--data", self.data_dir] + args
        # a warm LuaLaTeX server the child starts (texfork.py) ends with this desk; builds and
        # warm-ups get the same environment, so a warm-up's server is the build's
        env = dict(os.environ, **texfork.environ(owner=os.getpid()))
        with open(log_path, "wb") as log:
            return subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=ROOT, start_new_session=True, env=env)

    def warm(self, project):
        """Have the warm LuaLaTeX servers of the project's next builds ready, in the background
        (`review-desk warm`, bundle.warm; its output in warm.log): when the desk starts and after
        each build but a part build that ran as one. -> the child process, or None (no LuaLaTeX build)."""
        try:
            entry = self._project(project)
        except BuildError:
            return None
        if entry["build"].get("engine") != "lualatex":
            return None
        directory = self._dir(project)
        os.makedirs(directory, exist_ok=True)
        proc = self._child(["warm", project], os.path.join(directory, "warm.log"))
        threading.Thread(target=proc.wait, daemon=True).start()
        return proc

    def warm_all(self):
        """warm() every project of the config (the desk's start)."""
        for project in sorted((self.config.raw.get("projects") or {}) if self.config else {}):
            self.warm(project)

    def _wait(self, status, log_path):
        code = status["_proc"].wait()
        done = dict(status)
        done.pop("_proc", None)
        done.update({"state": "ok" if code == 0 else "failed", "exit_code": code, "finished": util.now(),
                     "seconds": round(time.time() - status["started_at"], 1), "log_tail": tail(log_path)})
        current = bundle.current_bundle(self.data_dir, status["project"])[1]
        done["bundle"] = current["bundle_id"] if current else None
        # the part a part build built (bundle.run_build), for the status line
        done["part"] = (current.get("build") or {}).get("part") if current and code == 0 else None
        done["latex_errors"] = latex_errors(status["build_log"])
        if status.get("level") in bundle.PASS_LEVELS:
            done["full_build"] = full_build_reason(log_path)
            done["part_build"] = full_build_reason(log_path, PART_INSTEAD)
        done["marks_dropped"] = full_build_reason(log_path, MARKS_DROPPED)
        if code != 0:
            lines = [l for l in done["log_tail"] if l.strip()]
            done["message"] = (lines[-1] if lines else "the build failed (exit {})".format(code))[:300]
            done["latex_tail"] = tail(status["build_log"], TAIL_LINES)
        util.write_json(os.path.join(self._dir(status["project"]), "last.json"), done)
        self._prune(status["project"])
        with self.lock:
            self.last[status["project"]] = done
            if self.running is status:
                self.running = None
        if not (code == 0 and status.get("level") in bundle.PASS_LEVELS and not done.get("full_build")):
            # a build of bundle.PASS_LEVELS that ran as one leaves its copy and both servers as the
            # next builds need them
            self.warm(status["project"])

    def _prune(self, project):
        directory = self._dir(project)
        logs = sorted(n for n in os.listdir(directory) if n.startswith("b-") and n.endswith(".log"))
        for name in logs[:-KEEP_LOGS]:
            try:
                os.unlink(os.path.join(directory, name))
            except OSError:
                pass
