"""The project's LaTeX engine from the settings panel: config.Config.set_engine (only
build.engine changes in the file, written atomically) and POST /api/p/<project>/engine
(unknown values refused, 409 while a build runs, the next build uses the new engine)."""
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from reviewdesk import bundle, compile as compile_mod, config, server, util
from tests.helpers import Client
from tests.test_compile import GOOD, make

# mixed formatting, as hand-written configs have it: it must stay byte for byte
TEXT = """{
  "data_dir": "data",
  "projects": {
    "a": {"latex_root": "/x", "main": "m.tex",
          "build": {"work_dir": "b",   "engine":"lualatex", "commands": "auto"}},
    "b": {
      "latex_root": "/y", "main": "m.tex",
      "build": { "engine": "lualatex" }
    },
    "c": {"latex_root": "/z", "main": "m.tex", "build": {"work_dir": "c"}},
    "e": {"latex_root": "/v", "main": "m.tex", "build": {}},
    "d": {"latex_root": "/w", "main": "m.tex"}
  }
}
"""


class SetEngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, "review-desk.local.json")
        with open(self.path, "w") as handle:
            handle.write(TEXT)
        os.chmod(self.path, 0o600)
        self.cfg = config.Config(self.path)

    def text(self):
        with open(self.path) as handle:
            return handle.read()

    def test_only_the_engine_value_changes_and_the_config_is_reread(self):
        self.cfg.set_engine("a", "xelatex")
        self.assertEqual(self.text(), TEXT.replace('"engine":"lualatex"', '"engine":"xelatex"'))
        self.assertEqual(self.cfg.engine("a"), "xelatex")
        self.assertEqual(self.cfg.engine("b"), "lualatex")
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(sorted(os.listdir(self.dir)), ["review-desk.local.json"])

    def test_a_missing_engine_key_is_added_first_in_its_build(self):
        self.assertEqual(self.cfg.engine("c"), "pdflatex")
        self.cfg.set_engine("c", "lualatex")
        self.assertEqual(self.text(), TEXT.replace('{"work_dir": "c"}', '{"engine": "lualatex", "work_dir": "c"}'))
        self.cfg.set_engine("c", "pdflatex")
        self.assertEqual(json.loads(self.text())["projects"]["c"]["build"], {"engine": "pdflatex", "work_dir": "c"})

    def test_a_key_given_twice_changes_its_last_value(self):
        text = '{"data_dir": "d", "projects": {"a": {"latex_root": "/x", "main": "m", "build": {"engine": "xelatex", "engine": "pdflatex"}}}}'
        with open(self.path, "w") as handle:
            handle.write(text)
        self.cfg.set_engine("a", "lualatex")
        self.assertEqual(self.text(), text.replace('"pdflatex"', '"lualatex"'))

    def test_bad_values_and_projects_without_a_build_are_refused_untouched(self):
        for name, engine in (("a", "tectonic"), ("a", ""), ("d", "lualatex"), ("e", "lualatex"), ("nope", "lualatex")):
            with self.assertRaises(config.ConfigError):
                self.cfg.set_engine(name, engine)
        self.assertEqual(self.text(), TEXT)

    def test_a_failed_write_leaves_the_file_and_no_temporary(self):
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.cfg.set_engine("a", "xelatex")
        self.assertEqual(self.text(), TEXT)
        self.assertEqual(self.cfg.engine("a"), "lualatex")
        self.assertEqual(sorted(os.listdir(self.dir)), ["review-desk.local.json"])


class EngineServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg, self.project, self.data, self.top = make(tmp.name, GOOD, pause=1.5)
        self.server, base = server.start_in_thread(self.data, config=self.cfg)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.client = Client(base)
        self.client.login("Ann Lee")

    def file_engine(self):
        return util.read_json(self.cfg.path)["projects"]["demo"]["build"].get("engine")

    def wait(self):
        deadline = time.time() + 30
        while time.time() < deadline:
            build = self.client.call("/api/p/demo/compile")[1]["build"]
            if build and build["state"] != "running":
                return build
            time.sleep(0.1)
        self.fail("the build did not finish")

    def test_settings_show_the_engine_and_a_change_reaches_the_file_and_the_next_build(self):
        out = self.client.call("/api/p/demo/settings")[1]
        self.assertEqual((out["engine"], out["engines"]), ("pdflatex", ["pdflatex", "xelatex", "lualatex"]))
        status, out, _ = self.client.call("/api/p/demo/engine", {"engine": "xelatex"})
        self.assertEqual((status, out["engine"]), (200, "xelatex"))
        self.assertEqual(self.file_engine(), "xelatex")
        self.assertEqual(self.client.call("/api/p/demo/settings")[1]["engine"], "xelatex")
        self.assertEqual(self.client.call("/api/p/demo/compile", {})[0], 200)
        self.assertEqual(self.wait()["state"], "ok")
        manifest = bundle.current_bundle(self.data, "demo")[1]
        self.assertEqual(manifest["build"]["engine"], "xelatex")

    def test_unknown_engines_are_refused(self):
        for body in ({"engine": "tectonic"}, {}, {"engine": ["lualatex"]}):
            status, out, _ = self.client.call("/api/p/demo/engine", body)
            self.assertEqual(status, 400, body)
            self.assertIn("unknown engine", out["error"])
        self.assertIsNone(self.file_engine())

    def test_no_change_while_a_build_runs(self):
        self.assertEqual(self.client.call("/api/p/demo/compile", {})[0], 200)
        status, out, _ = self.client.call("/api/p/demo/engine", {"engine": "lualatex"})
        self.assertEqual(status, 409, out)
        self.assertIsNone(self.file_engine())
        self.wait()
        with util.file_lock(bundle.build_lock_path(self.data)):   # a publish from a shell
            self.assertEqual(self.client.call("/api/p/demo/engine", {"engine": "lualatex"})[0], 409)
        self.assertIsNone(self.file_engine())

    def test_leaving_lualatex_stops_the_warm_servers_and_choosing_it_warms_them(self):
        with mock.patch.object(compile_mod.Builds, "warm") as warm:
            self.assertEqual(self.client.call("/api/p/demo/engine", {"engine": "lualatex"})[0], 200)
            warm.assert_called_once_with("demo")
        work = self.cfg.project("demo")["build"]["work_dir"]
        with mock.patch.object(compile_mod.texfork, "stop") as stop, mock.patch.object(compile_mod.Builds, "warm"):
            self.assertEqual(self.client.call("/api/p/demo/engine", {"engine": "pdflatex"})[0], 200)
        self.assertEqual([c.args[0] for c in stop.call_args_list],
                         [os.path.join(work, "src"), os.path.join(work, bundle.PART_DIR)])
