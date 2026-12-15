"""The viewer's state kept by the server (viewstate.py, GET/POST ui/state)."""
import json
import os
import tempfile
import unittest

from reviewdesk import server, viewstate
from tests import helpers
from tests.helpers import Client

URL = "/api/p/demo/ui/state"


class ViewStateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        cls.cfg = helpers.make_config(cls.tmp.name, {"demo": {k: v for k, v in cls.project.items() if k != "id"}}, cls.data)
        helpers.publish(cls.project, cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data, config=cls.cfg)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def who(self, name):
        client = Client(self.base)
        self.assertEqual(client.login(name)[0], 200)
        return client

    def test_unknown_user_is_a_401(self):
        client = Client(self.base)
        self.assertEqual(client.call(URL)[0], 401)
        self.assertEqual(client.call(URL, {"sideTab": "plan"})[0], 401)

    def test_a_post_merges_per_top_level_key_and_a_get_answers_it(self):
        ann = self.who("Ann Lee")
        self.assertEqual(ann.call(URL, {"layout": {"visible": ["pdf", "src"], "weights": {"pdf": 1.5}}, "sideTab": "plan"})[0], 204)
        self.assertEqual(ann.call(URL, {"layout": {"visible": ["src"]}, "theme": "dark", "project": "demo"})[0], 204)
        state = ann.call(URL)[1]
        self.assertEqual(state["layout"], {"visible": ["src"]})   # shallow: the key's value is replaced
        self.assertEqual((state["sideTab"], state["theme"], state["project"]), ("plan", "dark", "demo"))
        ann.call(URL, {"sideTab": None, "toggles": {"comments": False}})
        state = ann.call(URL)[1]
        self.assertNotIn("sideTab", state)
        self.assertEqual(state["toggles"], {"comments": False})
        self.assertTrue(os.path.exists(os.path.join(self.data, "review", "demo", "viewers", "Ann_Lee.json")))
        self.assertTrue(os.path.exists(os.path.join(self.data, "viewers", "Ann_Lee.json")))

    def test_each_user_has_their_own(self):
        ann, bob = self.who("Ann Lee"), self.who("Bob Ray")
        ann.call(URL, {"place": {"file": "a.tex", "tabs": ["a.tex"], "pdf": {"page": 2, "scale": 1.2, "top": 30}}})
        self.assertEqual(bob.call(URL)[1].get("place"), None)
        bob.call(URL, {"place": {"file": "b.tex"}})
        self.assertEqual(ann.call(URL)[1]["place"]["file"], "a.tex")
        self.assertEqual(bob.call(URL)[1]["place"], {"file": "b.tex"})

    def test_bad_values_are_a_400_and_change_nothing(self):
        cat = self.who("Cat Doe")
        cat.call(URL, {"sideTab": "plan"})
        for bad in ({"nope": 1}, {"layout": []}, {"layout": {"visible": "pdf"}}, {"layout": {"weights": {"a": "x"}}},
                    {"toggles": {"comments": 1}}, {"toggles": {"other": True}}, {"place": {"tabs": [1]}},
                    {"place": {"pdf": {"page": "2"}}}, {"place": {"bad": 1}}, {"theme": 5},
                    {"sideTab": "x" * 101}, {"sideTab": "ok", "layout": 3}):
            self.assertEqual(cat.call(URL, bad)[0], 400, bad)
        self.assertEqual(cat.call(URL)[1], {"sideTab": "plan"})

    def test_the_state_is_at_most_64_kb(self):
        cat = self.who("Cat Doe")
        big = {"place": {"sel": ["x" * 1900] * 40, "scroll": ["y" * 1900] * 40}}
        self.assertEqual(cat.call(URL, big)[0], 413)
        with self.assertRaises(viewstate.ViewError):
            viewstate.update(self.data, "demo", "Cat Doe", {"place": {"sel": ["x" * 1900] * 20, "scroll": ["y" * 1900] * 20, "cursor": ["z" * 1900] * 20}})


if __name__ == "__main__":
    unittest.main()


class ReadsTest(unittest.TestCase):
    def test_mark_read_keeps_the_last_message_per_thread_beside_the_other_state(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            viewstate.update(d, "p", "Ann", {"sideTab": "plan"})
            t = {"id": "c-1", "messages": [{"id": "m1"}, {"id": "m2"}]}
            viewstate.mark_read(d, "p", "Ann", [t])
            self.assertEqual(viewstate.reads(d, "p", "Ann"), {"c-1": "m2"})
            self.assertEqual(viewstate.reads(d, "p", "Bob"), {})
            viewstate.update(d, "p", "Ann", {"sideTab": "x"})
            self.assertEqual(viewstate.reads(d, "p", "Ann"), {"c-1": "m2"})
