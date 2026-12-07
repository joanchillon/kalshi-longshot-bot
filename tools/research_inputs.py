"""Check the inputs of the research workflows (backtest.yml, analysis.yml) before anything runs.

The workflows pass every workflow_dispatch input through `env:`, never straight into `run:`,
and this script refuses anything outside a narrow format. Together that closes the shell
injection risk (the same one fixed in the Alpaca repo).

Usage (in a workflow step, inputs in env):
    python tools/research_inputs.py backtest
    python tools/research_inputs.py analysis
Exit 0 when every input is valid, 1 (with the reasons) otherwise. Standard library only.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_/]*\.py$")
PIP_RE = re.compile(r"^[A-Za-z0-9_.=<>-]+( [A-Za-z0-9_.=<>-]+)*$")
DIGITS_RE = re.compile(r"^[0-9]{1,5}$")
FLAG_NAMES = ("BT_ALL", "BT_LONG", "BT_MVE", "BT_MAKERFEE", "BT_WIDE", "BT_TRADES")


def check_script(script, root=ROOT):
    if not SCRIPT_RE.match(script or ""):
        return [f"script {script!r}: only letters, digits, _ and / ending in .py"]
    path = os.path.join(root, script)
    if not os.path.isfile(path):
        return [f"script {script!r}: no such file in the repo"]
    return []


def check_pip(pip):
    if pip == "":
        return []
    if not PIP_RE.match(pip):
        return [f"pip {pip!r}: only package names (letters, digits, _ . = < > -) separated by single spaces"]
    if any(p.startswith("-") for p in pip.split(" ")):
        return [f"pip {pip!r}: options are not allowed, only package names"]
    return []


def check_backtest(env):
    bad = []
    for name in ("BT_DAYS", "BT_TO"):
        if not DIGITS_RE.match(env.get(name, "")):
            bad.append(f"{name} {env.get(name)!r}: a whole number of days")
    for name in FLAG_NAMES:
        if env.get(name, "0") not in ("0", "1"):
            bad.append(f"{name} {env.get(name)!r}: 0 or 1")
    spread = env.get("BT_MAX_SPREAD", "")
    if spread and not DIGITS_RE.match(spread):
        bad.append(f"BT_MAX_SPREAD {spread!r}: blank or a whole number of cents")
    rules = env.get("BT_RULES", "")
    if rules:
        try:
            if not isinstance(json.loads(rules), dict):
                bad.append("BT_RULES: must be a JSON object")
        except ValueError:
            bad.append("BT_RULES: not valid JSON")
    return bad


def check_analysis(env, root=ROOT):
    return check_script(env.get("SCRIPT", ""), root) + check_pip(env.get("PIP", ""))


def main(argv, env=None):
    env = os.environ if env is None else env
    kind = argv[1] if len(argv) > 1 else ""
    if kind == "backtest":
        bad = check_backtest(env)
    elif kind == "analysis":
        bad = check_analysis(env)
    else:
        print("usage: research_inputs.py backtest|analysis")
        return 1
    for b in bad:
        print("invalid input:", b)
    if not bad:
        print("inputs ok")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
