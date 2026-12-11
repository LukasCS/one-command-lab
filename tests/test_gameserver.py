import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "roles", "gameserver", "files"))
import gameserver  # noqa: E402


class GameTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.game = gameserver.Game(os.path.join(self.dir.name, "game.db"))

    def tearDown(self):
        self.game.db.close()
        self.dir.cleanup()

    def test_best_roll_is_kept(self):
        self.game.roll("ana", 40)
        self.game.roll("ana", 90)
        r = self.game.roll("ana", 10)
        self.assertEqual(r["best"], 90)
        self.assertEqual(self.game.scores(), [{"player": "ana", "best": 90, "rolls": 3}])

    def test_scores_are_best_first_and_at_most_ten(self):
        for i in range(15):
            self.game.roll(f"p{i:02d}", i + 1)
        s = self.game.scores()
        self.assertEqual(len(s), 10)
        self.assertEqual([x["best"] for x in s], list(range(15, 5, -1)))

    def test_data_survives_a_restart(self):
        self.game.roll("bo", 77)
        self.game.db.close()
        again = gameserver.Game(self.game.path)
        self.assertEqual(again.scores()[0]["best"], 77)
        self.game = again


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.game = gameserver.Game(os.path.join(self.dir.name, "game.db"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gameserver.make_handler(self.game))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.game.db.close()
        self.dir.cleanup()

    def post(self, body):
        req = urllib.request.Request(self.base + "/roll", data=json.dumps(body).encode(), method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_roll_scores_health_metrics(self):
        code, r = self.post({"player": "ana"})
        self.assertEqual(code, 200)
        self.assertTrue(1 <= r["roll"] <= 100)
        with urllib.request.urlopen(self.base + "/health") as h:
            self.assertEqual(json.loads(h.read()), {"ok": True, "players": 1})
        with urllib.request.urlopen(self.base + "/metrics") as m:
            text = m.read().decode()
        self.assertIn("game_players 1\n", text)
        self.assertIn("game_rolls_total 1\n", text)

    def test_bad_names_are_refused(self):
        for bad in ["", "a b", "x" * 25, 5, "<script>"]:
            self.assertEqual(self.post({"player": bad})[0], 400, bad)


if __name__ == "__main__":
    unittest.main()
