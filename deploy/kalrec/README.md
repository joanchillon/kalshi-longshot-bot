# kalrec: the Kalshi recorder VM (phase 1)

Separate Always Free VM (`kalrec`, Ubuntu 24.04 aarch64, A1 1 OCPU / 6 GB, 50 GB disk), same subnet and Bastion as
kapp-main. Plan: `kalshi/planes/registrador_oracle.md` (not in the repo). It has **no Kalshi key**, only public GET
calls, and it does not touch the engine. User `kalrec` has no sudo and no shell.

Phase 1 runs two third party recorders unchanged plus the uploader and the watchdog:

| Unit | What | Writes |
|---|---|---|
| `kalrec-rec-publica.service` (always on) | `external/rec_publica.py --every 600` | `/srv/kalrec/data/rec_publica/` (`AAAA-MM-DD.jsonl`, `latido.txt`, `ALARMA.txt`) |
| `kalrec-portwatch.timer` (every 6 h at :15) | `external/portwatch_rec.py` (IMF PortWatch, not Kalshi) | `/srv/kalrec/data/portwatch/` |
| `kalrec-portwatch-check.timer` (hourly :45) | `portwatch_rec.py check` (its own ALARMA.txt after 13 h) | same |
| `kalrec-uploader.timer` (hourly :05) | `uploader.py`: one tar per flow and hour + `.sha256` to bucket `kalshi-rec`, `if-none-match: *` | `/srv/kalrec/outbox`, `/srv/kalrec/state/uploader.json` |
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

## When something trips

* `ALARMA.txt` in `data/rec_publica/`: the recorder stopped itself after 2 cycles without data and is not
  restarted while the file is there. Look at `latido.txt`, then
  `sudo -u kalrec mv /srv/kalrec/data/rec_publica/ALARMA.txt /srv/kalrec/data/rec_publica/ALARMA_resuelta_$(date -u +%Y%m%dT%H%MZ).txt && sudo systemctl start kalrec-rec-publica`.
* `DISK_LOW`: free space, then `sudo rm /srv/kalrec/state/DISK_LOW && sudo systemctl stop kalrec-diskguard.service &&
  sudo systemctl start kalrec-rec-publica kalrec-portwatch.timer`.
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
