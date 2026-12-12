# kalrec: the Kalshi recorder VM (phases 1 and 2)

Separate Always Free VM (`kalrec`, Ubuntu 24.04 aarch64, A1 1 OCPU / 6 GB, 50 GB disk), same subnet and Bastion as
kapp-main. Plan: `kalshi/planes/registrador_oracle.md` (not in the repo). It has **no Kalshi key**, only public GET
calls, and it does not touch the engine. User `kalrec` has no sudo and no shell.

Phase 1 runs two third party recorders unchanged plus the uploader and the watchdog; phase 2 adds two more
(moved from Joan's PC, also unchanged). LLMFwd and Paridad stay on the PC.

| Unit | What | Writes |
|---|---|---|
| `kalrec-rec-publica.service` (always on) | `external/rec_publica.py --every 600` | `/srv/kalrec/data/rec_publica/` (`AAAA-MM-DD.jsonl`, `latido.txt`, `ALARMA.txt`) |
| `kalrec-lip.service` (always on, phase 2) | `external/lip_recorder.py` (v2.2): books, trades, listing, LIP programs every 180 s | `data/lip_recorder/` and K-BOOK (weather books) in `data/kbook/book/<day>/` |
| `kalrec-hourly-wx.service` (phase 2, until `HWX_END` 2027-06-01 19:30 UTC) | `external/hourly_wx.py` (v1): hourly temperature books and Weather Index every 60 s | `data/hourly_wx/` |
| `kalrec-portwatch.timer` (every 6 h at :15) | `external/portwatch_rec.py` (IMF PortWatch, not Kalshi) | `/srv/kalrec/data/portwatch/` |
| `kalrec-portwatch-check.timer` (hourly :45) | `portwatch_rec.py check` (its own ALARMA.txt after 13 h) | same |
| `kalrec-uploader.timer` (hourly :05) | `uploader.py`: one `.tar.gz` per flow and hour + `.sha256` to bucket `kalshi-rec`, `if-none-match: *`; once a UTC day is closed, `<flow>/<day>/MANIFEST_<day>.json` | `/srv/kalrec/outbox`, `/srv/kalrec/state/uploader.json` |
| `kalrec-watchdog.timer` (every 5 min) | `watchdog.py`: freshness (2 cycles), ALARMA.txt, DISK_LOW, uploader; pings healthchecks | nothing |
| `kalrec-diskguard.path` | stops the recorders when `state/DISK_LOW` appears (< 3 GB free) | nothing |

The external files are byte for byte copies (`tools/recorder/external/SHA256SUMS`); `install.sh` refuses to install
if a hash differs. Never edit them here: changes go to their owner.

## Install (operator, in Oracle Cloud Shell, with the `oracle-edit` approval checked first)

```
# 1. code: clone with the read-only token exactly as in deploy/oracle/README.md section 2 (to ~/kalshi-src), then
git -C ~/kalshi-src fetch -q origin && git -C ~/kalshi-src checkout -q <merged main SHA>
rm -rf ~/kalrec-src && mkdir -p ~/kalrec-src/tools ~/kalrec-src/deploy
cp -r ~/kalshi-src/tools/recorder ~/kalrec-src/tools/ && cp -r ~/kalshi-src/deploy/kalrec ~/kalrec-src/deploy/
git -C ~/kalshi-src rev-parse HEAD > ~/kalrec-src/VERSION
(cd ~/kalrec-src/tools/recorder/external && sha256sum -c SHA256SUMS)      # both OK, else stop
cp ~/kalrec-src/deploy/kalrec/kalrec-ssh.sh ~/ && chmod +x ~/kalrec-ssh.sh

# 2. copy to the VM through the Bastion (the VM has no GitHub key)
~/kalrec-ssh.sh true                                       # opens the bastion session (uses ~/.ssh/kalrec)
~/kalrec-ssh.sh "rm -rf ~/kalrec-src"                    # so scp does not nest an old copy
~/kalrec-ssh.sh --scp ~/kalrec-src kalrec:kalrec-src

# 3. harden (firewall: SSH only from the Bastion, security updates only) and install
~/kalrec-ssh.sh -t 'sudo bash ~/kalrec-src/deploy/kalrec/harden.sh'
~/kalrec-ssh.sh -t 'sudo bash ~/kalrec-src/deploy/kalrec/install.sh'

# 4. Joan: the kalrec healthchecks URL (a new check, not the engine's K2), hidden prompt
~/kalrec-ssh.sh -t sudo /srv/kalrec/app/deploy/kalrec-set-hc.sh

# 5. check
~/kalrec-ssh.sh 'systemctl --no-pager status kalrec-rec-publica; systemctl list-timers "kalrec-*" --no-pager'
~/kalrec-ssh.sh 'sudo journalctl -u kalrec-watchdog -n 5 --no-pager; ls -la /srv/kalrec/data/*/'
# after the first :05 with quiet files (rec_publica's day file is packed after the UTC day closes, +70 min):
~/kalrec-ssh.sh 'sudo journalctl -u kalrec-uploader -n 20 --no-pager'
# once, at install: with ALARMA.txt present a killed recorder must not come back (NRestarts stays the same)
~/kalrec-ssh.sh 'sudo -u kalrec touch /srv/kalrec/data/rec_publica/ALARMA.txt && sudo systemctl kill kalrec-rec-publica && sleep 45 && systemctl show -p NRestarts,ActiveState kalrec-rec-publica && sudo -u kalrec rm /srv/kalrec/data/rec_publica/ALARMA.txt && sudo systemctl start kalrec-rec-publica'
```

Update later: repeat 1 to 3 with the new SHA (`install.sh` replaces code and units, never data or state), then
`sudo systemctl restart kalrec-rec-publica`.

## Phase 2 install (on a VM with phase 1 already running; `oracle-edit` approval checked first)

Nothing new to create in Oracle (same VM, bucket and policy). `install.sh` is the same script: it adds the two
recorders, the `msvcrt` shim (`tools/recorder/shim/msvcrt.py`, a `flock` stand-in the recorders need on Linux,
copied into the venv's site-packages so it works with `python -I`), `requests`, the new folders and units.

```
# 1 to 3 of the phase 1 install with the merged main SHA: copy, sha256sum -c (4 OK now), then only
~/kalrec-ssh.sh -t 'sudo bash ~/kalrec-src/deploy/kalrec/install.sh'
# (rec_publica keeps running untouched; the uploader writes .tar.gz from its next run)

# checks (right away)
~/kalrec-ssh.sh '/srv/kalrec/venv/bin/python -I -c "import msvcrt, requests, oci; print(msvcrt.__file__, requests.__version__, oci.__version__)"'
~/kalrec-ssh.sh 'systemctl --no-pager status kalrec-lip kalrec-hourly-wx | grep -E "Active|Main PID"'
# after ~5 min: a good scan in each status.json (last_ok_end_utc recent, error null), and files in the day folders
~/kalrec-ssh.sh 'sudo cat /srv/kalrec/data/lip_recorder/status.json /srv/kalrec/data/hourly_wx/status.json'
~/kalrec-ssh.sh 'sudo ls /srv/kalrec/data/lip_recorder/books/$(date -u +%Y%m%d) /srv/kalrec/data/kbook/book/$(date -u +%Y%m%d) | tail -3'
~/kalrec-ssh.sh 'sudo tail -3 /srv/kalrec/data/lip_recorder/scans/scans_$(date -u +%Y%m%d).csv /srv/kalrec/data/hourly_wx/scans/scans_$(date -u +%Y%m%d).csv'
# one instance only: a second copy must print "ya hay otro registrador en marcha; salgo" at once (only with the
# service active; the timeout stops it if it got the lock after all)
~/kalrec-ssh.sh 'sudo -u kalrec timeout 20 env LIP_REC_DIR=/srv/kalrec/data/lip_recorder /srv/kalrec/venv/bin/python -I /srv/kalrec/app/external/lip_recorder.py'
# watchdog: "ping ok (0 problems)" within 10 min
~/kalrec-ssh.sh 'sudo journalctl -u kalrec-watchdog -n 3 --no-pager'
# after the next :05 with quiet files (data files are packed 70 min after they are written): lip_recorder,
# kbook and hourly_wx tars (.tar.gz) uploaded; after the first UTC day closes (+80 min), one MANIFEST per flow
~/kalrec-ssh.sh 'sudo journalctl -u kalrec-uploader -n 30 --no-pager | grep -E "packed|manifest|done|FAIL|CLASH"'
~/kalrec-ssh.sh 'df -h /srv/kalrec; sudo du -sh /srv/kalrec/data/*'
```

What is packed: every data file once it has not changed for 70 min. Never packed: `status.json` and `state.json`
(rewritten every scan; the watchdog reads `status.json`), `recorder.lock`, `recorder.log*` (rotated) and `*.tmp`.
Append-only files are packed: `scans/scans_<day>.csv` goes quiet when its UTC day closes, so it goes up once;
`gaps.csv` only grows at a restart or after failed scans, and each change goes up as a small `gaps.csv.rev<n>`.

`MANIFEST_<day>.json` (one per flow and UTC day, in `<flow>/<day>/`): every file of that day (by its write time)
with tar member, sha256, size, revision and tar name, plus the recorder version (script name and sha256, the
version in its `status.json`, the deployed repo SHA). It is written once every file of the day is uploaded,
never rewritten, and the PC pull saves it next to that day's files.

## Volume (phase 2 estimate, from the PC recorders' real days, measured on 8 Dec 2026)

| Flow | Per day (already gzip) |
|---|---|
| `lip_recorder` (books 217 MB + trades 33 MB + listing/programs/markets, small) | ~250 MB |
| `kbook` (K-BOOK weather books, a copy of part of the same books) | ~30 MB |
| `hourly_wx` (book 6.2 MB + index 12 MB) | ~18 MB |
| `rec_publica`, `portwatch` (phase 1) | a few MB |
| **Total** | **~300 MB/day** |

* Disk (50 GB): 21 days kept locally x 0.3 GB = ~6.3 GB, plus logs (< 60 MB), the venv and Ubuntu (~6 GB): about
  13 GB used, 37 GB free. If uploads stop, local data grows 0.3 GB/day (nothing unuploaded is deleted): ~4 months
  before the 3 GB floor (`DISK_LOW`). The tars are gzip again over gzip files: almost no gain, but no harm.
* Bucket (20 GB, objects deleted after 14 days): 14 x 0.3 GB = ~4.2 GB.
* Requests to the bucket per month (limit 50,000): uploads about 3 flows x 24 h x 2 (tar + .sha256) plus
  rec_publica, portwatch and 5 MANIFESTs a day with their .sha256: ~170 a day, ~5,100 a month. PC pull: 2 GETs per
  object it takes (~5,100) plus one listing an hour of up to ~2,400 objects (3 pages: ~2,200). About 12,500 a
  month in total, a quarter of the limit (a `head` only happens on a rare 412).
* Memory: `MemoryMax` 2 GB (rec_publica) + 1.5 GB (lip) + 0.5 GB (hourly_wx) + 1 GB (uploader) on a 6 GB VM.

## Parity with the PC and cutting the PC copy (by hand, the testers decide)

For at least 3 full UTC days both copies run: the PC tasks `KalshiResearch-LIPRecorder` and
`KalshiResearch-HourlyWX` and kalrec. The pull brings kalrec's files to
`D:\Research\kalshi\data\raw\oracle_rec\<flow>\<day the tar was packed>\<path inside the flow>` (for example
`lip_recorder\2026-12-11\books\20261210\books_...jsonl.gz`); the PC's own copy stays in `data\lip_recorder`,
`data\raw\book` and `data\raw\hourly_wx`. For each of those days the testers compare, per flow:

1. Scans: rows and `ok=1` in `scans/scans_<day>.csv`, and the rows of `gaps.csv` for that day (kalrec must have
   no gap the PC does not have, except the install).
2. Files: count per kind (`books`, `trades`, `listing`, `programs`, `markets`; `book` for kbook; `index`, `book`,
   `listing` for hourly_wx) and their sizes, against the day's `MANIFEST_<day>.json` (sha256 of each file).
3. Content: trade ids of the day (kalrec should hold every PC trade id; it can hold more), markets per scan
   (`universe` in `scans`), cities per Weather Index scan.

If all three days match (differences explained only by the 3 or 1 minute offset between the two scanners), the
testers write it in their report and the Coordinator asks Joan. Then, on the PC, by hand:

```
schtasks /Change /TN "KalshiResearch-LIPRecorder" /Disable
schtasks /Change /TN "KalshiResearch-HourlyWX" /Disable
# stop the running copies (the tasks start them every 10 min; disabling stops new starts)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'lip_recorder|hourly_wx' } | Select-Object ProcessId, CommandLine
```

then stop those processes and keep the tasks disabled (not deleted) for 14 days, as the way back. The research
scripts then read kalrec's copy from `oracle_rec`.

## When something trips

* `ALARMA.txt` in `data/rec_publica/`: the recorder stopped itself after 2 cycles without data and is not
  restarted while the file is there. Look at `latido.txt`, then
  `sudo -u kalrec mv /srv/kalrec/data/rec_publica/ALARMA.txt /srv/kalrec/data/rec_publica/ALARMA_resuelta_$(date -u +%Y%m%dT%H%MZ).txt && sudo systemctl start kalrec-rec-publica`.
* `DISK_LOW`: free space, then `sudo rm /srv/kalrec/state/DISK_LOW && sudo systemctl stop kalrec-diskguard.service &&
  sudo systemctl start kalrec-rec-publica kalrec-lip kalrec-hourly-wx kalrec-portwatch.timer`.
* `kalrec-lip` or `kalrec-hourly-wx` failed: same as below (3 crashes in 2 h). Their own trace is in
  `data/<flow>/recorder.log` and `status.json` (`error`). The watchdog reads `last_ok_end_utc` there, so scans that
  keep failing are caught even while the process runs. `kalrec-hourly-wx` inactive after 2027-06-01 19:30 UTC is
  normal: the campaign ended, its ExecCondition keeps it stopped and the watchdog no longer checks it. To extend it,
  change `HWX_END` in the unit (one line, read by both the script and the ExecCondition), reinstall and start it.
* `ALARMA.txt` in the PC pull folder (`D:\Research\kalshi\data\raw\oracle_rec\`): nothing new came down from the
  bucket for 7 days. **Read by the Jefe de pruebas**, who checks the VM (watchdog, uploader log)
  and tells the Coordinator. One object that cannot be used (unsafe tar, or a sha256 that never matches, as a
  NAME_CLASH leaves it) is reported once in the pull log (`BAD_TAR` / `SHA_MISMATCH ... skipped from now on`), kept
  in `_pull_state.json` under `bad` and skipped; it never stops the other objects or the heartbeat.
* `kalrec-rec-publica` failed (not ALARMA): it crashed 3 times in 2 h and systemd stopped retrying. Look at
  `journalctl -u kalrec-rec-publica`, fix, then `sudo systemctl reset-failed kalrec-rec-publica && sudo systemctl start kalrec-rec-publica`.
* Upload failures are retried every hour (the tar stays in `outbox/` as pending). A 412 means the name is
  already in the bucket: it is never overwritten. Same sha256 (in the object metadata): counted as done. Other
  content: `NAME_CLASH` in the uploader log and ours goes up under a new name (`_2`).

## Notes

* `portwatch_rec.py` has its output folder fixed as `D:/Research/kalshi/data/raw/portwatch`. On Linux that is a
  relative path, so the units run it in `/srv/kalrec/run/portwatch`, where `install.sh` makes that path a symlink to
  `/srv/kalrec/data/portwatch`. Proposal for its owner (tester 3): read the folder from an environment variable
  (for example `PORTWATCH_OUT`, defaulting to today's path), then the symlink can go.
* `rec_publica.py` appends to one file per UTC day, so that file is uploaded once, after the day closes. Until then
  it is only on the VM (kept 21 days).
* Rollback: plan section 11. The engine does not notice.
