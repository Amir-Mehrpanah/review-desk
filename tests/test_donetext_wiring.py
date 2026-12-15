"""The desk's wiring of donetext (server.App): the startup check and a /live change send
a done node changed on disk to trial and log it; a reviewer's editor save keeps it done;
the reviewer setting a node done records its text."""
import os
import unittest

from reviewdesk import donetext, server
from tests.test_donetext import CH, DoneTextFixture


class StubConfig:
    def __init__(self, entry):
        self.entry = entry
        self.raw = {"projects": {"t": entry}}

    def project(self, name):
        return dict(self.entry)


class WiringTest(DoneTextFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.data, "review", "t"))
        self.app = server.App.__new__(server.App)   # only what the done wiring needs
        self.app.data_dir = self.data
        self.app.config = StubConfig({"id": "t", "latex_root": self.tex, "plan_dir": self.plans, "main": "main.tex"})
        self.app.done_seen_lock = server.threading.Lock()
        self.app.done_seen = {}

    def test_startup_records_then_disk_change_flips_and_logs(self):
        self.app.done_startup()
        self.assertEqual(sorted(donetext.load(self.data, "t")), ["c-p1", "c-p2"])
        self.app.done_live("t", {"ch.tex": "a"})
        self.write(CH.replace("First paragraph.", "First paragraph, by an agent."))
        self.assertEqual(self.app.done_live("t", {"ch.tex": "b"}), ["c-p1"])
        self.assertEqual(self.statuses()["c-p1"], "trial")
        with open(os.path.join(self.data, "review", "t", "done-trial.log")) as handle:
            self.assertIn("c-p1 done -> trial", handle.read())

    def test_agent_run_end_checks_all_files(self):
        self.app.done_startup()
        self.write(CH.replace("Second paragraph.", "Second paragraph, by an agent."))
        self.assertEqual(self.app.done_run_end("t"), ["c-p2"])
        self.assertEqual(self.statuses()["c-p2"], "trial")

    def test_editor_save_keeps_done(self):
        self.app.done_startup()
        new = CH.replace("Second paragraph.", "Second paragraph, by the reviewer.")
        self.write(new)
        self.assertEqual(self.app.done_desk_save("t", "ch.tex", CH), ["c-p2"])
        self.assertEqual(self.app.done_check("t", ["ch.tex"]), [])
        self.assertEqual(self.statuses()["c-p2"], "done")

    def test_status_set_done_records_and_other_forgets(self):
        self.app.done_status_set("t", "c-p3", "done")
        self.assertEqual(donetext.load(self.data, "t")["c-p3"], donetext.fingerprint("Third paragraph."))
        self.app.done_status_set("t", "c-p3", "trial")
        self.assertNotIn("c-p3", donetext.load(self.data, "t"))


if __name__ == "__main__":
    unittest.main()
