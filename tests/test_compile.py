"""The Compile button: a publish of the working tree (where desk saves go),
directly and through the server, with a stand-in build command (no TeX needed)."""
import json
import os
import re
import sys
import time
import unittest

from reviewdesk import bundle, server, source
from tests import helpers
from tests.helpers import Client, snapshot

# Writes main.pdf in the build copy; prints the edited line so the test can see what was built.
GOOD = "import shutil; shutil.copyfile({pdf!r}, 'main.pdf'); print(open('sec/intro.tex').read())"
# GOOD once the test has released it (release(), or the temp dir's removal): the build is
# still running while the test looks.
HELD = "import os, time\nwhile os.path.exists({hold!r}): time.sleep(0.01)\n" + GOOD.replace("; ", "\n")
BAD = ("import sys; print('! Undefined control sequence.'); "
       "print('sec/intro.tex:3: Undefined control sequence.'); sys.exit(1)")


def make(tmp, script):
    """A git project published once, plus a config whose build runs `script`. -> (cfg, project, data, top)"""
    project, data, top = helpers.make_project(tmp)
    helpers.publish(project, data)
    helpers.write(hold(tmp), "")
    entry = dict(project)
    entry.pop("id")
    entry["build"] = {"work_dir": os.path.join(tmp, "build"),
                      "commands": [[sys.executable, "-c", script.format(hold=hold(tmp), pdf=project["pdf"])]]}
    return helpers.make_config(tmp, {"demo": entry}, data), project, data, top


def hold(tmp):
    """The file that holds a HELD build while it exists."""
    return os.path.join(tmp, "hold-build")


def release(tmp):
    os.remove(hold(tmp))


def edit(top, text="\\section{Intro}\n\\label{sec:intro}\nEdited in the page.\n\nSecond paragraph.\n"):
    """A desk save: into the project's working tree."""
    src = source.Source.at(os.path.join(top, "tex"))
    return src.save("sec/intro.tex", text, src.read("sec/intro.tex")[1])


class CompileServerTest(helpers.ServerMixin, unittest.TestCase):
    def start(self, script):
        self.tmp = self.case_dir()
        self.cfg, self.project, self.data, self.top = make(self.tmp.name, script)
        return self.serve(self.data, self.cfg)

    def wait(self, client, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            build = client.call("/api/p/demo/compile")[1]["build"]
            if build and build["state"] != "running":
                return build
            time.sleep(0.1)
        self.fail("the build did not finish")

    def test_compile_runs_in_the_background_once_and_clears_the_stale_notice(self):
        client = self.start(HELD)
        edit(self.top)
        before = snapshot(self.top)
        old = client.call("/api/p/demo/status")[1]
        self.assertEqual(old["repo"]["changed"], ["sec/intro.tex"])
        self.assertTrue(client.call("/api/p/demo/compile")[1]["can_build"])
        t0 = time.time()
        status, out, _ = client.call("/api/p/demo/compile", {})
        started = time.time()
        self.assertEqual(status, 200)
        self.assertLess(started - t0, 1.0, "starting a build must not wait for it")
        self.assertTrue(out["started"])
        self.assertEqual((out["build"]["state"], out["build"]["user"]), ("running", "Ann Lee"))
        # a second click (another reviewer) shows the running build instead of starting one
        bob = Client(self.base)
        bob.login("Bob Ray")
        status, again, _ = bob.call("/api/p/demo/compile", {})
        self.assertEqual(status, 200)
        self.assertFalse(again["started"])
        self.assertEqual((again["build"]["id"], again["build"]["user"]), (out["build"]["id"], "Ann Lee"))
        # the server answers while the build runs
        t0 = time.time()
        self.assertEqual(bob.call("/api/p/demo/comments")[0], 200)
        self.assertLess(time.time() - t0, 1.0)
        running = client.call("/api/p/demo/compile")[1]["build"]
        self.assertEqual(running["state"], "running")
        self.assertGreaterEqual(running["elapsed"], 0)
        release(self.tmp.name)
        held = time.time() - started
        done = self.wait(client)
        self.assertEqual(done["state"], "ok", done)
        self.assertNotEqual(done["bundle"], old["bundle"])
        self.assertGreaterEqual(done["seconds"], held)   # the build's time, held until release
        self.assertTrue(any(line.startswith("bundle ") for line in done["log_tail"]), done["log_tail"])
        with open(done["build_log"]) as handle:
            # the build saw the saved edit (its copy carries word marks, commentmarks.py)
            self.assertIn("Edited in the page.", re.sub(r"\\rdw\{\d+\}", "", handle.read()))
        new = client.call("/api/p/demo/status")[1]
        self.assertEqual((new["bundle"], new["repo"]["changed"]), (done["bundle"], []))
        self.assertEqual(client.call("/api/p/demo/compile")[1]["build"]["id"], done["id"])
        self.assertEqual(snapshot(self.top), before, "the project itself was written")
        log = os.path.join(self.data, "builds", "demo", done["log"])
        self.assertTrue(os.path.isfile(log))

    def test_a_failed_build_reports_the_latex_errors_and_keeps_the_old_bundle(self):
        client = self.start(BAD)
        edit(self.top)
        old = client.call("/api/p/demo/status")[1]["bundle"]
        self.assertTrue(client.call("/api/p/demo/compile", {})[1]["started"])
        done = self.wait(client)
        self.assertEqual(done["state"], "failed")
        self.assertNotEqual(done["exit_code"], 0)
        self.assertIn("produced no PDF", done["message"])
        self.assertIn("! Undefined control sequence.", done["latex_errors"])
        self.assertIn("sec/intro.tex:3: Undefined control sequence.", done["latex_tail"])
        status = client.call("/api/p/demo/status")[1]
        self.assertEqual((status["bundle"], status["repo"]["changed"]), (old, ["sec/intro.tex"]))

    def test_the_compile_level_reaches_the_build(self):
        # the stand-in engine prints the main file it was given (the build copy's)
        client = self.start("import shutil; shutil.copyfile({pdf!r}, 'main.pdf'); print('MAIN<' + open('main.tex').read() + '>MAIN')")
        with open(os.path.join(self.top, "tex", "main.tex")) as handle:
            source_lines = handle.read().count("\n")
        out = client.call("/api/p/demo/compile", {})[1]   # no level: normal
        self.assertEqual(out["build"]["level"], "normal")
        done = self.wait(client)
        self.assertEqual((done["state"], done["level"]), ("ok", "normal"), done)
        with open(done["build_log"]) as handle:
            main = re.search(r"MAIN<(.*)>MAIN", handle.read(), re.S).group(1)
        self.assertEqual(main.count("\n"), source_lines, "a line moved: SyncTeX lines would not be the source's")
        manifest = client.call("/api/p/demo/manifest")[1]["manifest"]
        self.assertEqual((manifest["build"]["level"], manifest["build"]["part"]), ("normal", None))
        for level in ("fast", "figures", "skip"):   # no such level
            self.assertEqual(client.call("/api/p/demo/compile", {"level": level})[0], 400)
        out = client.call("/api/p/demo/compile", {"level": "part"})[1]
        self.assertEqual(out["build"]["level"], "part")
        part = self.wait(client)   # the build config's engine is pdflatex: the full build, with the reason
        self.assertEqual(part["state"], "ok", part)
        self.assertIn("needs LuaLaTeX, not pdflatex", part["full_build"])
        manifest = client.call("/api/p/demo/manifest")[1]["manifest"]
        self.assertEqual((manifest["build"]["level"], manifest["build"]["part"]), ("normal", None))
        self.assertIn("needs LuaLaTeX", manifest["build"]["full_build"])
        self.set_build(engine="lualatex")
        part = (self.wait(client) if client.call("/api/p/demo/compile", {"level": "part"})[1]["started"] else None)
        self.assertEqual(part["full_build"], "no edited file")   # nothing changed since the full build

    def set_build(self, **changes):
        with open(self.cfg.path) as handle:
            raw = json.load(handle)
        raw["projects"]["demo"]["build"].update(changes)
        with open(self.cfg.path, "w") as handle:
            json.dump(raw, handle)
        self.cfg.raw = raw

    def test_compile_needs_a_session_a_config_and_a_build(self):
        client = self.start(GOOD)
        self.assertEqual(Client(self.base).call("/api/p/demo/compile", {})[0], 401)
        # a server started without a config cannot build
        bare, base = server.start_in_thread(self.data)
        try:
            other = Client(base)
            other.login("Ann Lee")
            status, out, _ = other.call("/api/p/demo/compile", {})
            self.assertEqual(status, 400)
            self.assertFalse(other.call("/api/p/demo/compile")[1]["can_build"])
        finally:
            bare.shutdown()
            bare.server_close()
        # a project with a prebuilt PDF and no build
        with open(self.cfg.path) as handle:
            raw = json.load(handle)
        del raw["projects"]["demo"]["build"]
        with open(self.cfg.path, "w") as handle:
            json.dump(raw, handle)
        self.cfg.raw = raw
        self.assertEqual(client.call("/api/p/demo/compile", {})[0], 400)

    def test_the_desk_warms_up_after_a_build_but_a_part_build(self):
        """After a build the desk has the warm LuaLaTeX servers of the next builds ready
        (Builds.warm, bundle.warm); not after a part build that ran as one (its copy and
        both servers are as the next builds need them), nor for another engine."""
        client = self.start(GOOD)
        builds = self.server.RequestHandlerClass.app.builds
        self.assertIsNone(builds.warm("demo"))   # pdflatex: no warm server
        self.set_build(engine="lualatex")
        calls = []
        builds.warm = calls.append
        client.call("/api/p/demo/compile", {})
        self.assertEqual(self.wait(client)["state"], "ok")
        self.assertEqual(calls, ["demo"])

        class Done:
            def wait(self):
                return 0
        log = os.path.join(self.tmp.name, "part.log")
        for text, warmed in (("publish: edited part only: sec/intro (1 edited: sec/intro.tex)\n", []),
                             ("publish: edited part only: no edited file; running the full build instead\n", ["demo"])):
            calls.clear()
            with open(log, "w") as handle:
                handle.write(text)
            builds._wait({"id": "b-x", "project": "demo", "level": "part", "started_at": time.time(), "_proc": Done(),
                          "build_log": log}, log)
            self.assertEqual(calls, warmed, text)

    def test_what_ran_at_the_alone_level(self):
        """A build's status says what ran: an alone build that ran as one (no warm-up), as a part
        build (part_build, no warm-up) or as a full build (full_build, warmed up)."""
        client = self.start(GOOD)
        builds = self.server.RequestHandlerClass.app.builds
        self.set_build(engine="lualatex")
        calls = []
        builds.warm = calls.append

        class Done:
            def wait(self):
                return 0
        log = os.path.join(self.tmp.name, "level.log")
        cases = [("alone", "publish: edited part alone: sec/intro (1 edited: sec/intro.tex)\n", None, None, []),
                 ("alone", "publish: edited part alone: sec/intro: its first page also holds earlier material in the full "
                  "build; running the edited part only instead\npublish: edited part only: sec/intro (1 edited: sec/intro.tex)\n",
                  "sec/intro: its first page also holds earlier material in the full build", None, []),
                 ("alone", "publish: edited part alone: no edited file; running the full build instead\n", None,
                  "no edited file", ["demo"])]
        for level, text, part_build, full_build, warmed in cases:
            calls.clear()
            with open(log, "w") as handle:
                handle.write(text)
            builds._wait({"id": "b-x", "project": "demo", "level": level, "started_at": time.time(), "_proc": Done(),
                          "build_log": log}, log)
            done = builds.last["demo"]
            self.assertEqual((done["part_build"], done["full_build"], calls), (part_build, full_build, warmed), text)
            self.assertNotIn("durations", done)

    def test_last_build_survives_a_restart(self):
        client = self.start(GOOD)
        client.call("/api/p/demo/compile", {})
        done = self.wait(client)
        again, base = server.start_in_thread(self.data, config=self.cfg)
        try:
            other = Client(base)
            other.login("Ann Lee")
            self.assertEqual(other.call("/api/p/demo/compile")[1]["build"]["id"], done["id"])
        finally:
            again.shutdown()
            again.server_close()


if __name__ == "__main__":
    unittest.main()
