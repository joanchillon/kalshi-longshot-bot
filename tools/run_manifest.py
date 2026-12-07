"""Pack the outputs of a research run into runs/<run folder>/ with a manifest.json.

Research results never go back into the repo: the workflows upload this folder as an
artifact, and on the PC the same layout is used under D:\\Research\\kalshi\\results.

Folder name: <UTC date and time>_<sha7>_<kind>_<label>, e.g. 20261206T2300Z_dc44096_backtest_d180-t0.
manifest.json: code SHA and ref, run id, kind, label, settings (BT_* and the analysis
inputs), Python and package versions, SHA-256 of each input file and of each output.

Usage:
    python tools/run_manifest.py --kind backtest --label d180-t0 --dest runs \\
        --input data/backtest_picks.csv --output data/backtest*.md --output data/research --changed-only
Prints the folder it wrote. Standard library only.
"""
import argparse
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


def build(kind, label, dest, inputs, outputs, env=None, now=None, root=".", changed_only=False):
    env = os.environ if env is None else env
    now = time.time() if now is None else now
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
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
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
    a = ap.parse_args(argv)
    run_dir, m = build(a.kind, a.label, a.dest, a.input, a.output, changed_only=a.changed_only)
    print(run_dir)
    print(len(m["outputs"]), "output files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
