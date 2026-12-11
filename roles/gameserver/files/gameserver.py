#!/usr/bin/env python3
"""A small game server: players roll dice, the best roll per player is kept.

Standard library only. Data is kept in SQLite. Prometheus metrics at /metrics.

  POST /roll    {"player": "ana"}   -> {"player": "ana", "roll": 57, "best": 81}
  GET  /scores                      -> top 10 players by best roll
  GET  /health                      -> {"ok": true, "players": 3}
  GET  /metrics                     -> Prometheus text format
"""
import argparse
import json
import os
import random
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAME = re.compile(r"^[A-Za-z0-9_-]{1,24}$")


class Game:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS players (name TEXT PRIMARY KEY, best INTEGER NOT NULL, rolls INTEGER NOT NULL)"
        )
        self.db.commit()
        self.rolls = 0
        self.requests = 0
        self.started = time.time()

    def roll(self, name, value=None):
        value = random.randint(1, 100) if value is None else value
        with self.lock:
            self.db.execute(
                "INSERT INTO players(name, best, rolls) VALUES(?, ?, 1) "
                "ON CONFLICT(name) DO UPDATE SET best = max(best, excluded.best), rolls = rolls + 1",
                (name, value),
            )
            self.db.commit()
            best = self.db.execute("SELECT best FROM players WHERE name = ?", (name,)).fetchone()[0]
            self.rolls += 1
        return {"player": name, "roll": value, "best": best}

    def scores(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT name, best, rolls FROM players ORDER BY best DESC, name LIMIT 10"
            ).fetchall()
        return [{"player": n, "best": b, "rolls": r} for n, b, r in rows]

    def players(self):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM players").fetchone()[0]

    def metrics(self):
        return (
            "# TYPE game_players gauge\n"
            f"game_players {self.players()}\n"
            "# TYPE game_rolls_total counter\n"
            f"game_rolls_total {self.rolls}\n"
            "# TYPE game_http_requests_total counter\n"
            f"game_http_requests_total {self.requests}\n"
            "# TYPE game_start_time_seconds gauge\n"
            f"game_start_time_seconds {self.started:.0f}\n"
        )


def make_handler(game):
    class Handler(BaseHTTPRequestHandler):
        server_version = "gameserver/1.0"

        def log_message(self, *args):
            pass

        def send(self, code, body, kind="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            game.requests += 1
            if self.path == "/health":
                self.send(200, {"ok": True, "players": game.players()})
            elif self.path == "/scores":
                self.send(200, game.scores())
            elif self.path == "/metrics":
                self.send(200, game.metrics(), "text/plain; version=0.0.4")
            else:
                self.send(404, {"error": "not found"})

        def do_POST(self):
            game.requests += 1
            if self.path != "/roll":
                return self.send(404, {"error": "not found"})
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                body = json.loads(self.rfile.read(length) or b"{}")
                name = body.get("player", "")
            except (ValueError, AttributeError):
                return self.send(400, {"error": "send JSON like {\"player\": \"ana\"}"})
            if not isinstance(name, str) or not NAME.match(name):
                return self.send(400, {"error": "player must be 1 to 24 letters, digits, _ or -"})
            self.send(200, game.roll(name))

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("GAME_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GAME_PORT", "7777")))
    ap.add_argument("--db", default=os.environ.get("GAME_DB", "/var/lib/gameserver/game.db"))
    a = ap.parse_args()
    game = Game(a.db)
    server = ThreadingHTTPServer((a.host, a.port), make_handler(game))
    print(f"listening on {a.host}:{a.port}, data in {a.db}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
