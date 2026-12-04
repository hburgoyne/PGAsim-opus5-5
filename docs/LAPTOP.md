# Running the live recorder on a laptop

The forward tests (H2b, H4, H5 in `docs/PREREGISTRATION.md`) are scored only from what this
recorder saves, from **2026-12-01**. A tournament week missed or cut by a gap of more than 2 hours
is lost to those tests. Nothing here places orders. Details of the files and the engine:
`docs/LIVE.md`.

## Once

```bash
git clone https://github.com/hburgoyne/PGAsim-opus5-5.git && cd PGAsim-opus5-5
python3 -m venv .venv             # Homebrew/system Python refuses pip installs outside a venv
.venv/bin/python -m pip install -e . pytest   # Python 3.11+; pandas < 3; no API keys needed
.venv/bin/python -m pytest -q tests   # should pass in a few seconds
```

## Start it (and leave it)

macOS, from the repo folder, laptop **plugged in**:

```bash
mkdir -p data/live && caffeinate -is nohup python3 -u -m scripts.live run >> data/live/recorder.log 2>&1 &
```

* `caffeinate -is` keeps the Mac awake while the process runs. The `-s` part only works on
  mains power: on battery the Mac can still sleep (always when the lid closes).
* `nohup ... &` lets you close the terminal window; `-u` writes the log line by line.
* `run` = recorder + paper-trading engine + desk UI at http://localhost:8765/. If you only care
  about the forward tests, `record` instead of `run` saves the same files with far less CPU (the
  engine and UI can be replayed later with `python -m scripts.live replay data/live/<id>`).

Windows: run `python -m scripts.live run` in a terminal you leave open, and set
*Settings > System > Power > When plugged in, put my device to sleep after: Never* and *Lid close
action (plugged in): Do nothing*. Linux: `systemd-inhibit python3 -m scripts.live run`.

Check it is alive: `tail data/live/recorder.log` (errors print there), `ls data/live/` (one folder per
ESPN event), or open the desk. Stop it: `pkill -f scripts.live`.

### Restart automatically (macOS, launchd)

A LaunchAgent restarts the recorder after a crash and at login (not before: after an update
reboot someone has to log in, or automatic login must be on). launchd jobs cannot read
`~/Documents`, `~/Desktop` or `~/Downloads` (macOS privacy protection; the job exits with code
78 or "operation not permitted"), so keep the clone elsewhere, e.g. `~/Code`.
`~/Library/LaunchAgents/com.pgasim.recorder.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.pgasim.recorder</string>
  <key>ProgramArguments</key><array>
    <string>/bin/zsh</string><string>-c</string>
    <string>cd "$HOME/Code/PGAsim-opus5-5" &amp;&amp; exec /usr/bin/caffeinate -is .venv/bin/python -u -m scripts.live run &gt;&gt; data/live/recorder.log 2&gt;&amp;1</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>/tmp/pgasim-recorder.launchd.log</string>
  <key>StandardErrorPath</key><string>/tmp/pgasim-recorder.launchd.log</string>
</dict></plist>
```

Start with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.pgasim.recorder.plist`,
stop with `launchctl bootout gui/$(id -u)/com.pgasim.recorder` (`pkill` alone is undone by
launchd within a minute). The README has the full command list.

## Each week (Monday-Wednesday, about 10 minutes)

```bash
git stash -u && git pull && git stash drop; python3 -m scripts.live prep
```

Refreshes results, ratings and world rankings so the engine's model is current. Prep rewrites
committed files in `data/`, which would block the next `git pull`; the stash drops last week's
prep output first (prep rebuilds it). The recordings do
not depend on it (replays rebuild ratings from data before each event), so a missed week only
affects the live desk.

## Will it keep running in the background indefinitely?

**Yes, while the process is alive and the laptop is awake.** It loops forever, and recovers by itself
from network errors and bad responses (it logs them and tries again next minute). It follows
the schedule without input: it records the event in progress, otherwise the next scheduled one
(so it records all week, from Monday's pre-event markets through Sunday's settlement, then moves to
the next event), and polls only every 10 minutes when ESPN lists nothing.

It **stops or pauses** when:

* **the laptop sleeps** (lid closed, battery saver, low battery): the process freezes and the
  recording has a gap; a gap over 2 hours during an event drops that event from H5. Keep it on
  mains power with the lid open (or closed with an external display, which keeps a Mac awake).
* **the laptop restarts or you log out**: nothing restarts it. Run the start command again; it
  carries on in the same folders and the paper engine rebuilds its state from the recording.
* **macOS or Windows updates** reboot the machine: same as above. Check after updates.

## How much storage?

Estimated from one measured poll of each feed (2026-11-29; a full-field ESPN scoreboard ~26 KB
compressed, all eight Kalshi series ~26 KB, leaderboard ~25 KB), recorded every minute, 24 hours
a day:

| | Per day | Per tournament week | Per year (~45 events) |
|---|---|---|---|
| Event days (Thu-Sun) | ~100-150 MB | | |
| Pre-event days (Mon-Wed) | ~30-60 MB | | |
| **Total** | | **~0.5-0.8 GB** | **~20-35 GB** |

Order books (every 5 minutes, up to 200 markets) are the least certain part of this estimate.
After the first event, measure the real figure:

```bash
python3 -m scripts.live size        # MB per event, per kind and per recorded day
```

`data/live/` is git-ignored (too large for the repository) and is the only copy of these data:
**back it up** after each event (external drive or cloud folder). A finished event folder can be
moved off the laptop and copied back when the forward tests are scored.
