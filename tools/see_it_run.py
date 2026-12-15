"""Runs the lab the README describes and checks what it says, on this machine.

    python tools/see_it_run.py            one lab run
    python tools/see_it_run.py --runs 3   three runs, as in the README's table

Ansible needs a Linux machine to run from, so a controller container (tools/Dockerfile.controller: Python 3.13,
ansible-core from requirements.txt, ssh, the Docker command line) does it. It is joined to the lab's network
(lab-net, 172.30.0.0/24) and starts the three lab servers through the host's Docker, exactly as `lab/lab.py test`
does on a Linux machine. Each run: the 5 unit tests of the game, then `lab/lab.py test` (the 18 checks), and its
results/lab-run.json is copied to results/lab-run-laptop-<n>.json.

Needs Docker with privileged containers (the lab servers run systemd). Exit code 1 when a check fails.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
IMAGE = "one-command-lab-controller"
NET, SUBNET = "lab-net", "172.30.0.0/24"
results = []
RECORD = os.environ.get("RECORD_SHOTS")   # set by tools/record_run.py: output as it comes, and pictures (tools/peek.py)


def check(name, good, detail=""):
    results.append(bool(good))
    print(("ok   " if good else "FAIL ") + name, detail, flush=True)


def docker(*args, timeout=600):
    return subprocess.run(["docker", *args], capture_output=True, timeout=timeout)


def clean():
    for host in ("game1", "monitor1", "backup1"):
        docker("rm", "-f", f"lab-{host}", timeout=120)
    docker("rm", "-f", "lab-controller", timeout=120)
    docker("network", "rm", NET, timeout=120)


def one_run(n):
    clean()
    made = docker("network", "create", "--subnet", SUBNET, NET)
    if made.returncode:
        check(f"run {n}: the lab network is free", False, made.stderr.decode(errors="replace")[-300:])
        return
    out = pathlib.Path(tempfile.mkdtemp(prefix="lab-out-"))
    # Files mounted from Windows arrive world-writable, and Ansible ignores an ansible.cfg in a world-writable
    # folder; the copy takes write rights from others. The committed results/lab-run.json is removed, so only
    # this run's file is copied out.
    script = ("mkdir /w && cd /src && tar --exclude=./lab/.ssh --exclude=./secrets -cf - . | tar -xf - -C /w && cd /w"
              " && chmod -R go-w /w && rm -f results/lab-run.json"
              " && python3 -m unittest discover -s tests -p 'test_*.py' 2>&1 | tail -3"
              # Every 2 s the game service's journal and status are copied out, so the last ones before the lab
              # is removed are kept for a failed run.
              "; (while sleep 2; do docker exec lab-game1 journalctl --no-pager -o short-precise -n 600 > /tmp/j 2>/dev/null && mv /tmp/j /out/game-journal.txt;"
              " docker exec lab-game1 sh -c 'systemctl status gameserver --no-pager; ss -ltnp' > /tmp/s 2>/dev/null && mv /tmp/s /out/game-status.txt; done) &"
              " python3 lab/lab.py test; code=$?; cp results/lab-run.json /out/ 2>/dev/null; exit $code")
    command = ["docker", "run", "--rm", "--name", "lab-controller", "--network", NET, "-v", "/var/run/docker.sock:/var/run/docker.sock",
               "-v", f"{ROOT}:/src:ro", "-v", f"{out}:/out", IMAGE, "bash", "-c", script]
    if RECORD:
        # The controller's output line by line as it comes, and pictures of Prometheus and the game meanwhile.
        sys.path.insert(0, str(ROOT / "tools"))
        from peek import Peek
        peek = Peek(RECORD, NET, IMAGE)
        peek.start()
        command[2:2] = ["-e", "PYTHONUNBUFFERED=1"]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        lines = []
        try:
            for raw in proc.stdout:
                line = re.sub(r"\x1b\[[0-9;]*m", "", raw.decode("utf-8", "replace")).rstrip()
                lines.append(line)
                print("  | " + line[:300], flush=True)
            proc.wait(timeout=1800)
        finally:
            peek.finish()
        ran = subprocess.CompletedProcess(command, proc.returncode)
        said = "\n".join(lines) + "\n"
    else:
        ran = docker(*command[1:], timeout=1800)
        said = re.sub(r"\x1b\[[0-9;]*m", "", ran.stdout.decode("utf-8", "replace") + ran.stderr.decode("utf-8", "replace"))
    unit = re.search(r"Ran (\d+) tests?.*?\n\s*\n?OK", said, re.S)
    check(f"run {n}: the game's unit tests pass", unit, unit.group(0).split()[1] + " tests" if unit else said[-800:])
    (out / "controller.log").write_text(said, encoding="utf-8")
    print(f"     full output: {out / 'controller.log'}")
    passed = re.findall(r"^PASS\s+(.*)$", said, re.M)
    failed = re.findall(r"^FAIL\s+(.*)$", said, re.M)
    check(f"run {n}: lab/lab.py test passes", ran.returncode == 0 and not failed and len(passed) >= 18,
          f"{len(passed)} checks ok, {len(failed)} failed" + ("" if ran.returncode == 0 else f"; exit {ran.returncode}: {said[-1500:]}"))
    for line in failed:
        print("     FAIL: " + line)
    found = out / "lab-run.json"
    if found.exists():
        data = json.loads(found.read_text(encoding="utf-8"))
        (ROOT / "results" / f"lab-run-laptop-{n}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        times = {k: v for k, v in data.items() if k.endswith("Seconds")}
        changed = {h: r.get("changed") for h, r in data.get("secondRunRecap", {}).items()}
        print(f"     times: {times}; second run changed: {changed}")
    if ran.returncode:
        print(f"     the game server's last journal and status: {out / 'game-journal.txt'}, {out / 'game-status.txt'}")
    clean()


def main():
    built = docker("build", "-q", "-t", IMAGE, "-f", str(ROOT / "tools" / "Dockerfile.controller"), str(ROOT), timeout=1800)
    check("the controller image builds (Python 3.13, ansible-core, ssh, docker)", built.returncode == 0, built.stderr.decode(errors="replace")[-500:])
    if built.returncode == 0:
        runs = int(sys.argv[sys.argv.index("--runs") + 1]) if "--runs" in sys.argv else 1
        for n in range(1, runs + 1):
            one_run(n)
    print(sum(results), "of", len(results))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
