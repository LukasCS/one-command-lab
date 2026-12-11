#!/usr/bin/env python3
"""Runs the playbooks against three local containers and checks the result.

  python3 lab/lab.py up      start three fresh "servers" (containers with systemd and SSH)
  python3 lab/lab.py down    remove them
  python3 lab/lab.py test    down, up, run site.yml twice, check everything, restore, down

Needs Docker and ansible-playbook (pip install -r requirements.txt).
LAB_BASE picks the base image (default ubuntu:24.04).
Writes results/lab-run.json.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NET, SUBNET = "lab-net", "172.30.0.0/24"
HOSTS = {"game1": "172.30.0.10", "monitor1": "172.30.0.11", "backup1": "172.30.0.12"}
IMAGE = "one-command-lab/node:24.04"
KEY = ROOT / "lab" / ".ssh" / "id_ed25519"
# faster timings for the test run only; real servers use group_vars/all.yml
FAST = ["-e", "prometheus_scrape_interval=5s", "-e", "game_down_for=15s"]

sys.stdout.reconfigure(encoding="utf-8")


def sh(*cmd, check=True, capture=True, **kw):
    r = subprocess.run(list(cmd), text=True, capture_output=capture, **kw)
    if check and r.returncode != 0:
        raise SystemExit(f"failed: {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r


def dexec(host, script, check=True):
    return sh("docker", "exec", f"lab-{host}", "sh", "-c", script, check=check)


def http(url, data=None, timeout=5):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return r.status, json.loads(body) if body[:1] in (b"{", b"[") else body.decode()


def wait(fn, seconds, step=1.0):
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


def down():
    for h in HOSTS:
        sh("docker", "rm", "-f", f"lab-{h}", check=False)
    sh("docker", "network", "rm", NET, check=False)


def up():
    base = os.environ.get("LAB_BASE", "ubuntu:24.04")
    if sh("docker", "image", "inspect", IMAGE, check=False).returncode != 0:
        if sh("docker", "image", "inspect", base, check=False).returncode != 0:
            if sh("docker", "pull", base, check=False).returncode != 0:
                raise SystemExit(f"cannot get {base}; build one with lab/make-base.sh and set LAB_BASE=lab-base:noble")
        sh("docker", "build", "--build-arg", f"BASE={base}", "-t", IMAGE, str(ROOT / "lab"), capture=False)
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "lab", "-f", str(KEY))
    sh("docker", "network", "create", "--subnet", SUBNET, NET, check=False)
    v1 = "cgroup2fs" not in sh("stat", "-fc", "%T", "/sys/fs/cgroup").stdout
    cg = ["--cgroupns=host", "-v", "/sys/fs/cgroup:/sys/fs/cgroup:rw"] if v1 else ["--cgroupns=private"]
    for h, ip in HOSTS.items():
        sh("docker", "run", "-d", "--name", f"lab-{h}", "--hostname", h, "--network", NET, "--ip", ip,
           "--privileged", *cg, "--tmpfs", "/run", "--tmpfs", "/run/lock", IMAGE)
    pub = KEY.with_suffix(".pub").read_text()
    for h in HOSTS:
        # what a cloud provider does on first boot: own host keys, the owner's SSH key
        dexec(h, "rm -f /etc/ssh/ssh_host_* && ssh-keygen -A >/dev/null && mkdir -p /root/.ssh && chmod 700 /root/.ssh")
        sh("docker", "exec", "-i", f"lab-{h}", "sh", "-c", "cat > /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys", input=pub)
    for h, ip in HOSTS.items():
        ok = wait(lambda: sh("ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                             "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=3", f"root@{ip}", "true",
                             check=False).returncode == 0, 60)
        if not ok:
            raise SystemExit(f"no SSH to {h}")
    print("lab is up:", ", ".join(f"{h} {ip}" for h, ip in HOSTS.items()))


def playbook(name, *extra):
    exe = shutil.which("ansible-playbook") or str(Path(sys.executable).parent / "ansible-playbook")
    t = time.time()
    r = subprocess.run([exe, name, *FAST, *extra], cwd=ROOT, text=True, capture_output=True,
                       env={**os.environ, "ANSIBLE_FORCE_COLOR": "0", "ANSIBLE_NOCOLOR": "1"})
    secs = time.time() - t
    recap = {m[0]: {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", m[1])}
             for m in re.findall(r"^(\S+)\s+:\s+(ok=.*)$", r.stdout, re.M)}
    return r, secs, recap


results, failed = [], 0


def check(name, ok, detail=""):
    global failed
    results.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    failed += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail != "" else ""), flush=True)


def test():
    down()
    t0 = time.time()
    up()
    up_secs = time.time() - t0
    run = {"upSeconds": round(up_secs, 1)}

    r, secs, recap = playbook("site.yml")
    run["firstRunSeconds"] = round(secs, 1)
    run["firstRunRecap"] = recap
    if r.returncode != 0:
        print(r.stdout[-6000:], r.stderr[-3000:])
    check("site.yml sets up three fresh servers in one run", r.returncode == 0 and len(recap) == 3,
          f"{secs:.0f} s, changed " + ", ".join(f"{h} {v.get('changed')}" for h, v in recap.items()))

    r2, secs2, recap2 = playbook("site.yml")
    run["secondRunSeconds"] = round(secs2, 1)
    run["secondRunRecap"] = recap2
    check("a second run changes nothing", r2.returncode == 0 and all(v.get("changed") == 0 and v.get("failed") == 0 for v in recap2.values()),
          f"{secs2:.0f} s, changed " + ", ".join(f"{h} {v.get('changed')}" for h, v in recap2.items()))

    game = f"http://{HOSTS['game1']}:7777"
    for p in ["ana", "bo", "cy", "dee", "eli"]:
        http(game + "/roll", {"player": p})
    code, scores = http(game + "/scores")
    check("the game server answers from outside its server", code == 200 and len(scores) == 5, f"{len(scores)} players")
    check("the game server runs as its own user under systemd",
          dexec("game1", "systemctl show -p User --value gameserver").stdout.strip() == "gameserver"
          and dexec("game1", "systemctl is-enabled gameserver").stdout.strip() == "enabled")
    check("SSH password logins are off on every server",
          all("passwordauthentication no" in dexec(h, "sshd -T").stdout for h in HOSTS))
    ops = sh("ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             f"ops@{HOSTS['monitor1']}", "sudo -n true && echo ok", check=False)
    check("the admin user can log in with the key and use sudo", ops.stdout.strip() == "ok")

    prom = f"http://{HOSTS['monitor1']}:9090"
    def all_up():
        _, t = http(prom + "/api/v1/targets")
        act = t["data"]["activeTargets"]
        return act if len(act) == 5 and all(a["health"] == "up" for a in act) else None
    targets = wait(all_up, 90)
    check("Prometheus scrapes all 5 targets and all are up", targets,
          ", ".join(sorted(f"{a['labels']['job']} {a['labels']['instance']}" for a in targets or [])))
    players = wait(lambda: http(prom + "/api/v1/query?query=game_players")[1]["data"]["result"][0]["value"][1] == "5", 30)
    check("Prometheus sees the game's 5 players", players)
    _, rules = http(prom + "/api/v1/rules")
    names = sorted(r["name"] for g in rules["data"]["groups"] for r in g["rules"])
    check("the alert rules are loaded", {"GameServerDown", "HostDown", "BackupTooOld", "BackupNeverRan", "DiskAlmostFull"} <= set(names), ", ".join(names))

    check("the backup timer is on", dexec("game1", "systemctl is-enabled game-backup.timer").stdout.strip() == "enabled")
    b = dexec("game1", "systemctl start game-backup.service && echo done", check=False)
    check("a backup runs", b.stdout.strip() == "done", b.stderr.strip()[-300:])
    snaps = dexec("game1", ". /etc/restic/game.env && restic snapshots --json", check=False)
    n = len(json.loads(snaps.stdout or "[]"))
    check("the backup is on the backup server", n == 1, f"{n} snapshot")
    stamp = wait(lambda: http(prom + "/api/v1/query?query=game_backup_last_success_timestamp_seconds")[1]["data"]["result"], 30)
    check("Prometheus sees the time of the last backup", stamp)
    shell = dexec("game1", f"ssh -o BatchMode=yes {HOSTS['backup1']} id", check=False)
    check("the backup key cannot open a shell on the backup server", shell.returncode != 0 and "uid=" not in shell.stdout,
          (shell.stdout + shell.stderr).strip()[-120:])

    # lose the data, then restore it
    before = scores
    dexec("game1", "systemctl stop gameserver && rm -f /var/lib/gameserver/game.db* && systemctl start gameserver")
    wait(lambda: http(game + "/health")[0] == 200, 20)
    lost = http(game + "/health")[1]["players"]
    rr, rsecs, _ = playbook("restore.yml")
    run["restoreSeconds"] = round(rsecs, 1)
    after = http(game + "/scores")[1]
    check("restore.yml brings back the lost data", lost == 0 and rr.returncode == 0 and after == before,
          f"players after the loss {lost}, after the restore {len(after)}, {rsecs:.0f} s")

    # the game server stops: does the alert fire?
    def game_alerts():
        _, a = http(prom + "/api/v1/alerts")
        return [x for x in a["data"]["alerts"] if x["labels"]["alertname"] == "GameServerDown"]
    def firing():
        return [x for x in game_alerts() if x["state"] == "firing"]
    # start the clock from a clean state: the restore stopped the server for a moment
    def clean():
        _, q = http(prom + '/api/v1/query?query=up{job="gameserver"}')
        return q["data"]["result"][0]["value"][1] == "1" and not game_alerts()
    wait(clean, 60)
    time.sleep(6)  # one more scrape after the restore
    check("no game alert is pending before the stop", clean())
    dexec("game1", "systemctl stop gameserver")
    t1 = time.time()
    f = wait(firing, 120)
    run["alertSeconds"] = round(time.time() - t1, 1)
    check("GameServerDown fires when the game server stops", f, f"{run['alertSeconds']} s after the stop (rule waits 15 s)")
    dexec("game1", "systemctl start gameserver")
    t2 = time.time()
    gone = wait(lambda: not firing(), 120)
    run["resolveSeconds"] = round(time.time() - t2, 1)
    check("the alert clears when it is back", gone, f"{run['resolveSeconds']} s")

    down()
    run["when"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    run["ansible"] = sh(shutil.which("ansible-playbook") or "ansible-playbook", "--version").stdout.splitlines()[0]
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "lab-run.json").write_text(json.dumps({**run, "passed": len(results) - failed, "failed": failed, "checks": results}, indent=2) + "\n")
    print(f"\n{len(results) - failed} of {len(results)} checks passed")
    return failed == 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "test"
    if cmd == "up":
        up()
    elif cmd == "down":
        down()
    elif cmd == "test":
        try:
            ok = test()
        finally:
            down()
        sys.exit(0 if ok else 1)
    else:
        raise SystemExit(__doc__)
