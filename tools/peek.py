"""Pictures of the lab while tools/see_it_run.py runs it, for the recorded replay page (tools/record_run.py).

Only used when RECORD_SHOTS is set. Two small forwarding containers on the lab network (the controller image, a few lines of Python) forward Prometheus
(monitor1:9090) and the game (game1:7777) to 127.0.0.1 on this machine, and a headless Chrome takes a picture of
Prometheus' targets and alerts answers (its API; Ubuntu's package has no web UI pages) whenever they change,
and of the game's scores once.
The pictures go into the RECORD_SHOTS folder; record_run.py puts them on the run's timeline.
"""
import html
import json
import pathlib
import subprocess
import threading
import time
import urllib.request

# name: (port on this machine, where it goes, own address on the lab network, away from the servers' .10 to .12)
FORWARDS = {"lab-peek-prom": (19090, "172.30.0.11:9090", "172.30.0.200"), "lab-peek-game": (17777, "172.30.0.10:7777", "172.30.0.201")}


# A TCP forwarder with the standard library: listen on PORT, connect each client to TARGET.
FORWARD = """
import socket, sys, threading
port, host, tport = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
def pipe(a, b):
    try:
        while (d := a.recv(65536)):
            b.sendall(d)
    except OSError:
        pass
    finally:
        a.close(); b.close()
s = socket.create_server(("0.0.0.0", port))
while True:
    c, _ = s.accept()
    try:
        u = socket.create_connection((host, tport), timeout=5)
        u.settimeout(None)
    except OSError:
        c.close(); continue
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
"""


def _docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, timeout=300)


def stop():
    for name in FORWARDS:
        _docker("rm", "-f", name)


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


class Peek:
    def __init__(self, folder, network, image):
        self.image = image
        self.folder = pathlib.Path(folder)
        self.network = network
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        stop()
        for name, (port, target, ip) in FORWARDS.items():
            _docker("run", "-d", "--name", name, "--network", self.network, "--ip", ip, "-p", f"127.0.0.1:{port}:{port}", self.image,
                    "python3", "-c", FORWARD, str(port), *target.split(":"))
        self.thread.start()

    def finish(self):
        self.done.set()
        self.thread.join(timeout=60)
        stop()

    def _show(self, page, url, body, rows, columns):
        """The answer of one API call drawn as a page: the URL, the time, and the fields of the answer as a table.
        (Ubuntu's prometheus package has no web UI pages, so the API answers are shown instead.)"""
        cells = "".join("<tr>" + "".join(f"<td>{html.escape(str(r.get(c, '')))}</td>" for c in columns) + "</tr>" for r in rows)
        page.set_content(f"""<html><body style="font:15px system-ui;margin:24px;background:#fff;color:#111">
<h2 style="margin:0 0 4px">GET {html.escape(url)}</h2><p style="color:#555;margin:0 0 16px">answered at {time.strftime('%H:%M:%S')} on this laptop, through the lab network</p>
<table style="border-collapse:collapse" border="1" cellpadding="6"><tr>{"".join(f"<th>{c}</th>" for c in columns)}</tr>{cells}</table>
<pre style="margin-top:18px;font-size:11px;color:#444;white-space:pre-wrap">{html.escape(body[:1500])}</pre></body></html>""")

    def _shot(self, page, name, note):
        page.screenshot(path=str(self.folder / f"{name}.png"), full_page=True)
        print(f"     picture: {note}", flush=True)

    def _run(self):
        from playwright.sync_api import sync_playwright
        seen_targets, seen_alerts, scores_taken, n = None, None, False, 0
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            while not self.done.is_set():
                time.sleep(2)
                targets = _get("http://127.0.0.1:19090/api/v1/targets")
                if targets is None:
                    continue
                up = targets.count('"health":"up"')
                if up != seen_targets and up >= 1:
                    seen_targets = up
                    n += 1
                    try:
                        act = json.loads(targets)["data"]["activeTargets"]
                        rows = [{"job": a["labels"].get("job"), "instance": a["labels"].get("instance"), "health": a.get("health"),
                                 "lastError": a.get("lastError")} for a in act]
                        self._show(page, "http://172.30.0.11:9090/api/v1/targets", targets, rows, ["job", "instance", "health", "lastError"])
                        self._shot(page, f"{n:02d}-prometheus-targets", f"Prometheus /api/v1/targets, {up} of 5 targets up")
                    except Exception as e:
                        print(f"     picture failed: {e}", flush=True)
                alerts = _get("http://127.0.0.1:19090/api/v1/alerts")
                state = None
                if alerts is not None:
                    state = "firing" if '"state":"firing"' in alerts else "pending" if '"state":"pending"' in alerts else "none"
                if state is not None and state != seen_alerts and seen_targets:
                    seen_alerts = state
                    n += 1
                    try:
                        rows = [{"alertname": a["labels"].get("alertname"), "instance": a["labels"].get("instance"), "state": a.get("state"),
                                 "activeAt": a.get("activeAt")} for a in json.loads(alerts)["data"]["alerts"]]
                        self._show(page, "http://172.30.0.11:9090/api/v1/alerts", alerts, rows, ["alertname", "instance", "state", "activeAt"])
                        self._shot(page, f"{n:02d}-prometheus-alerts", f"Prometheus /api/v1/alerts, an alert {state}" if state != "none" else "Prometheus /api/v1/alerts, nothing pending or firing")
                    except Exception as e:
                        print(f"     picture failed: {e}", flush=True)
                if not scores_taken and (_get("http://127.0.0.1:17777/scores") or "[]").strip() not in ("[]", ""):
                    scores_taken = True
                    n += 1
                    try:
                        body = _get("http://127.0.0.1:17777/scores") or "[]"
                        rows = json.loads(body)
                        rows = rows if isinstance(rows, list) and rows and isinstance(rows[0], dict) else [{"answer": body}]
                        self._show(page, "http://172.30.0.10:7777/scores", body, rows, list(rows[0].keys()))
                        self._shot(page, f"{n:02d}-game-scores", "the game's /scores answer, seen from outside its server")
                    except Exception as e:
                        print(f"     picture failed: {e}", flush=True)
            browser.close()
