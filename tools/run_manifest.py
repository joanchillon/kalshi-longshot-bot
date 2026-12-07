"""Pack the outputs of a research run into runs/<run folder>/ with a manifest.json.

Research results never go back into the repo: the workflows upload this folder as an
artifact, and on the PC the same layout is used under D:\\Research\\kalshi\\results.

Folder name: <UTC date and time>_<sha7>_<kind>_<label>, e.g. 20261206T2300Z_dc44096_backtest_d180-t0.
manifest.json: code SHA and ref, run id, kind, label, settings (BT_* and the analysis
inputs), Python and package versions, SHA-256 of each input file and of each output, and
result_type (BACKTEST, OOS, PAPER, LIVE, SHADOW, RESEARCH: never mix types in one figure),
asof_utc, data_range_utc (the window the run covers, so OOS can be checked) and environment
(actions or pc).

Usage:
    python tools/run_manifest.py --kind backtest --label d180-t0 --dest runs \\
        --input data/backtest_picks.csv --output data/backtest*.md --output data/research --changed-only \\
        --result-type BACKTEST --data-days-ago 180 0
Prints the folder it wrote. Standard library only.
"""
import argparse
import calendar
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time

SETTING_PREFIXES = ("BT_",)
SETTING_NAMES = ("SCRIPT", "PIP")
LABEL_RE = re.compile(r"[^A-Za-z0-9_.-]+")
# what kind of number the run produces; never mix types in one figure (research standard)
RESULT_TYPES = ("BACKTEST", "OOS", "PAPER", "LIVE", "SHADOW", "RESEARCH")
ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def iso(t):
    return time.strftime(ISO_FMT, time.gmtime(t))


def days_ago_range(from_days, to_days, asof):
    """Data window of a replay that covers from_days ago to to_days ago, counted from asof."""
    f, t = int(from_days), int(to_days)
    if f < t or t < 0:
        raise ValueError(f"bad window: from {f} days ago to {t} days ago")
    return {"from": iso(asof - f * 86400), "to": iso(asof - t * 86400)}


def environment(env):
    return "actions" if env.get("GITHUB_ACTIONS") == "true" else "pc"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def expand(patterns):
    """Files matched by the patterns; a folder means every file under it. Sorted, no repeats."""
    out = []
    for p in patterns:
        for hit in sorted(glob.glob(p)) or []:
            if os.path.isdir(hit):
                for d, _, files in os.walk(hit):
                    out += [os.path.join(d, f) for f in sorted(files)]
            elif os.path.isfile(hit):
                out.append(hit)
    seen, uniq = set(), []
    for f in out:
        k = os.path.normpath(f)
        if k not in seen:
            seen.add(k)
            uniq.append(k)
    return uniq


def changed_files(root="."):
    """Files that differ from the checked out commit or are new (git status), as normalized
    paths relative to root. None when git is not available (then every output is kept)."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "-z"],
                           cwd=root, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    out = set()
    entries = r.stdout.split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        status, path = e[:2], e[3:]
        if "R" in status or "C" in status:
            i += 1                          # renames carry the old path as the next entry
        if "D" in status:
            continue
        out.add(os.path.normpath(path))
    return out


def packages():
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, timeout=120)
        return sorted(line for line in r.stdout.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        return []


def settings(env):
    return {k: env[k] for k in sorted(env)
            if env[k] != "" and (k.startswith(SETTING_PREFIXES) or k in SETTING_NAMES)}


def folder_name(kind, label, env, now):
    stamp = time.strftime("%Y%m%dT%H%MZ", time.gmtime(now))
    sha7 = (env.get("GITHUB_SHA") or "local")[:7]
    parts = [stamp, sha7, LABEL_RE.sub("-", kind)]
    if label:
        parts.append(LABEL_RE.sub("-", label))
    return "_".join(parts)


def build(kind, label, dest, inputs, outputs, env=None, now=None, root=".", changed_only=False,
          result_type=None, asof=None, data_range=None):
    """asof: the moment the data was taken (epoch, default now). data_range: {"from", "to"} UTC
    strings of the window the run covers, or None when the run has no time window."""
    if result_type not in RESULT_TYPES:
        raise ValueError(f"result_type must be one of {', '.join(RESULT_TYPES)}, got {result_type!r}")
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    asof = now if asof is None else asof
    name = folder_name(kind, label, env, now)
    run_dir = os.path.join(dest, name)
    os.makedirs(run_dir, exist_ok=True)
    out_files = {}
    keep = changed_files(root) if changed_only else None
    for f in expand(outputs):
        if keep is not None and os.path.normpath(os.path.relpath(f, root)) not in keep:
            continue                        # already in git at this commit: not this run's output
        rel = os.path.relpath(f, root).replace(os.sep, "/")
        target = os.path.join(run_dir, "outputs", rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(f, target)            # copy: the run's own data is never moved or rewritten
        out_files[rel] = sha256(target)
    manifest = {
        "kind": kind,
        "label": label,
        "folder": name,
        "created_utc": iso(now),
        "result_type": result_type,
        "asof_utc": iso(asof),
        "data_range_utc": data_range,
        "environment": environment(env),
        "code": {"sha": env.get("GITHUB_SHA", ""), "ref": env.get("GITHUB_REF", ""),
                 "repo": env.get("GITHUB_REPOSITORY", "")},
        "github_run": {"id": env.get("GITHUB_RUN_ID", ""), "attempt": env.get("GITHUB_RUN_ATTEMPT", "")},
        "settings": settings(env),
        "python": platform.python_version(),
        "packages": packages(),
        "inputs": {os.path.relpath(f, root).replace(os.sep, "/"): sha256(f) for f in expand(inputs)},
        "outputs": out_files,
        "outputs_filter": "changed or new vs the commit" if keep is not None else "all",
    }
    with open(os.path.join(run_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
        f.write("\n")
    return run_dir, manifest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--dest", default="runs")
    ap.add_argument("--input", action="append", default=[])
    ap.add_argument("--output", action="append", default=[])
    ap.add_argument("--changed-only", action="store_true",
                    help="keep only outputs that git sees as new or changed")
    ap.add_argument("--result-type", required=True, choices=RESULT_TYPES)
    ap.add_argument("--data-days-ago", nargs=2, metavar=("FROM", "TO"),
                    help="the run covers FROM days ago to TO days ago (backtest windows)")
    ap.add_argument("--data-from", help="start of the data window, UTC (YYYY-MM-DDTHH:MM:SSZ)")
    ap.add_argument("--data-to", help="end of the data window, UTC")
    ap.add_argument("--asof", default="", help="when the run started, UTC (YYYY-MM-DDTHH:MM:SSZ); default now")
    a = ap.parse_args(argv)
    now = time.time()
    asof = now
    if a.asof:                                  # the run's start, so asof and the data window match the run
        asof = calendar.timegm(time.strptime(a.asof, ISO_FMT))
        if asof > now + 60:
            ap.error("--asof is in the future")
    if a.data_days_ago and (a.data_from or a.data_to):
        ap.error("use --data-days-ago or --data-from/--data-to, not both")
    if bool(a.data_from) != bool(a.data_to):
        ap.error("--data-from and --data-to go together")
    rng = None
    if a.data_days_ago:
        rng = days_ago_range(a.data_days_ago[0], a.data_days_ago[1], asof)
    elif a.data_from:
        for v in (a.data_from, a.data_to):
            time.strptime(v, ISO_FMT)          # refuse anything that is not a UTC timestamp
        if a.data_from > a.data_to:
            ap.error("--data-from is after --data-to")
        rng = {"from": a.data_from, "to": a.data_to}
    run_dir, m = build(a.kind, a.label, a.dest, a.input, a.output, now=now, changed_only=a.changed_only,
                       result_type=a.result_type, asof=asof, data_range=rng)
    print(run_dir)
    print(len(m["outputs"]), "output files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
