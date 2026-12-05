#!/usr/bin/env bash
# The 8 backtest parts one after another (never two at once; flock in the unit stops a second run),
# then the combined report. Raise parallelism only after the ARM tests show memory and live services stay safe.
set -eu
cd /srv/kalshi/app
mkdir -p /srv/kalshi/cache/bt && export ENGINE_DATA_DIR=/srv/kalshi/cache/bt BT_PARTS=8 BT_FROM=${BT_DAYS:-365}
for part in 0 1 2 3 4 5 6 7; do
  BT_PART=$part /srv/kalshi/venv/bin/python backtest.py
done
/srv/kalshi/venv/bin/python backtest.py combine data
/srv/kalshi/venv/bin/python data/analysis/report.py || true
