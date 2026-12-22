# One-Command Lab

Ansible playbooks that turn three fresh Ubuntu 24.04 servers into a small game setup with one command:

- **game server**: a small dice game (Python, SQLite) running as its own user under systemd, with Prometheus metrics;
- **monitoring**: Prometheus scraping every server and the game, with alert rules (game down, server down, backup too old, disk almost full);
- **backups**: a daily restic backup of the game database to a backup server over SFTP, a script to put the data back, and the time of the last good backup reported to Prometheus.

```
ansible-playbook site.yml      # set everything up (run it again: nothing changes)
ansible-playbook restore.yml   # put the game data back from the newest backup
```

Only `ansible-core` is needed: the roles use built-in modules and no Galaxy collections. All packages come from Ubuntu's own archive.

**See it: https://lukascs.github.io/one-command-lab/** (a recording of a real run on 2026-12-15: three fresh servers set up
by Ansible, the 18 checks, the restore and the GameServerDown alert firing and clearing, played back step by step with
the controller's output and Prometheus' answers. It sets up servers, so nothing could run in a browser tab; run it
yourself with the commands below.)

## Tested against local containers

`lab/lab.py test` starts three containers that act as fresh servers (Ubuntu 24.04 with systemd, SSH and Python only), runs the playbooks over SSH like on real servers, checks the result and removes the containers.

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
PATH=$PWD/.venv/bin:$PATH python3 lab/lab.py test
```

It needs Docker. The containers use `ubuntu:24.04`. Where Docker Hub cannot be reached, `sudo lab/make-base.sh` builds the same base from the Ubuntu archive with debootstrap; then run with `LAB_BASE=lab-base:noble`. The runs below used that base, because Docker Hub answered "429 Too Many Requests" on the machine they ran on.

The test makes 18 checks, among them:

- `site.yml` sets up all three servers in one run, and a second run reports 0 changes on every server;
- the game answers from outside its server, runs as its own user and starts at boot;
- SSH password logins are off; the admin user logs in with its key and can use sudo;
- Prometheus scrapes all 5 targets, sees the game's players and has the 5 alert rules loaded;
- a backup runs, lands on the backup server and its time shows in Prometheus; the backup key gets file transfer only, not a shell;
- after the game database is deleted, `restore.yml` brings back the same scores;
- when the game server stops, the GameServerDown alert fires, and it clears when the game is back.

The test run uses a 5-second scrape interval and a 15-second alert wait (`-e prometheus_scrape_interval=5s -e game_down_for=15s`); `group_vars/all.yml` keeps 15 seconds and 1 minute for real servers.

## Measured

Three runs of `lab/lab.py test` on one 4-core Linux machine, ansible-core 2.22.1. Last run in `results/lab-run.json`.

| Step | Run 1 | Run 2 | Run 3 |
|---|---:|---:|---:|
| `site.yml` on three fresh servers | 51 s | 48 s | 50 s |
| `site.yml` again (0 changes) | 22 s | 21 s | 21 s |
| `restore.yml` | 4 s | 4 s | 4 s |
| Game server stopped until GameServerDown fired | (not measured cleanly) | 17 s | 19 s |
| Game server back until the alert cleared | 5 s | 5 s | 5 s |

The first `site.yml` run changes 30 things on the game server, 17 on the monitoring server and 16 on the backup server. In run 1 the alert time was measured while a stop from the restore step was still in Prometheus, so it is left out; the test now waits for a clean state first.

### Run again on a laptop (2026-12-11)

`python tools/see_it_run.py --runs 3` runs the same test from Windows: Ansible cannot run on Windows, so a
controller container (`tools/Dockerfile.controller`: Python 3.13, ansible-core 2.22.1, ssh, the Docker command line)
joins the lab's network and starts the three servers through the host's Docker. Laptop: Intel Core Ultra 9 275HX,
Docker Desktop. Files: `results/lab-run-laptop-1.json` to `-3.json`.

| Step | Run 1 | Run 2 | Run 3 |
|---|---:|---:|---:|
| `site.yml` on three fresh servers | 101 s | 104 s | 91 s |
| `site.yml` again (0 changes) | 43 s | 35 s | 41 s |
| `restore.yml` | 4 s | 4 s | 4 s |
| Game server stopped until GameServerDown fired | 17 s | 17 s | 19 s |
| Game server back until the alert cleared | 5 s | 5 s | 5 s |

All 18 checks passed in those three runs. The first run changed 31 things on the game server, 19 on the monitoring
server and 17 on the backup server (one, two and one more than on the build machine).

Open problem: in 2 of 9 runs on the laptop, the game server did not answer the test's first request after the second
`site.yml` run (once "connection refused", once a 5-second timeout), so the test stopped there. Both happened before
the check saved the server's journal, and the 6 runs since then passed, so the cause is not known yet. When it
happens again, `tools/see_it_run.py` prints where the game server's last journal and `systemctl status` are.

## Using it on real servers

1. Put the servers' addresses in a copy of `inventory/lab.ini`, and the path to your SSH key in `ansible_ssh_private_key_file`.
2. Put your public key path in `admin_ssh_key_file` in `group_vars/all.yml`.
3. Run `ansible-playbook -i inventory/yours.ini site.yml`.

The backup password is made on the machine that runs Ansible, in `secrets/restic-password`, the first time. Keep a copy somewhere else: without it the backups cannot be read.

What it does not do: no firewall rules, no TLS on the game or on Prometheus, no Grafana (it is not in Ubuntu's archive).

## Files

- `site.yml`, `restore.yml`: the two playbooks.
- `roles/common`: packages, time zone, admin user, SSH without passwords, automatic security updates.
- `roles/node_exporter`: host metrics on every server.
- `roles/gameserver`: the game (`files/gameserver.py`) and its systemd service.
- `roles/monitoring`: Prometheus, with targets taken from the inventory and the alert rules.
- `roles/backup_server`: the backup user, limited to file transfer.
- `roles/backup_client`: restic, the backup key, the backup script, service and daily timer.
- `lab/`: the container lab (`lab.py`, `Dockerfile`, `make-base.sh`).
- `tests/test_gameserver.py`: 5 tests for the game program (`python3 -m unittest discover -s tests -p "test_*.py"`).

## License

MIT

## Screenshots

![The replay page](docs/replay.png)

![Recorded run, step 1](docs/recording/shot-01.png)

![Recorded run, step 6](docs/recording/shot-06.png)

![Recorded run, step 12](docs/recording/shot-12.png)
