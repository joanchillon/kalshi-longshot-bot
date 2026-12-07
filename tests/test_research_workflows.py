"""Research workflows (backtest.yml, analysis.yml): read-only, no shell injection, results as
artifacts with a manifest. Offline: no network, no YAML library (the workflow text is checked)."""
import json, os, re, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import research_inputs as ri
import run_manifest as rm

WF = os.path.join(ROOT, ".github", "workflows")
TEXT = {n: open(os.path.join(WF, n + ".yml"), encoding="utf-8").read() for n in ("backtest", "analysis")}


def run_blocks(text):
    """Every shell script in the workflow: the value of each run: key (single line or block)."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:- )?run:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2)
        if rest.strip() in ("|", ">", "|-", ">-"):
            body, i = [], i + 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                body.append(lines[i])
                i += 1
            out.append("\n".join(body))
        else:
            out.append(rest)
            i += 1
    return out


# 1. read-only: no write permission on contents, and nothing commits or pushes
for name, text in TEXT.items():
    assert re.search(r"^permissions:\n  contents: read$", text, re.M), name
    assert "contents: write" not in text, name
    for bad in ("git push", "git commit", "git reset", "git add"):
        assert bad not in text, (name, bad)
    assert "actions/upload-artifact" in text and "tools/run_manifest.py" in text, name
    # every checkout drops the token from .git/config
    assert text.count("actions/checkout@") == text.count("persist-credentials: false"), name
    # 2. no workflow input is pasted into a shell script: inputs only reach run: through env
    blocks = run_blocks(text)
    assert blocks, name
    for b in blocks:
        assert not re.search(r"(?<!\w)inputs\.|github\.event|\$\{\{", b), (name, b)
assert "actions: write" in TEXT["backtest"] and "actions: write" not in TEXT["analysis"]
# the input check runs before anything else uses the inputs
assert "tools/research_inputs.py backtest" in TEXT["backtest"]
assert re.search(r"  slice:\n    needs: check\n", TEXT["backtest"])
assert "needs: [check, slice]" in TEXT["backtest"] and "needs.check.result == 'success'" in TEXT["backtest"]
a = TEXT["analysis"]
assert a.index("tools/research_inputs.py analysis") < a.index("pip install") < a.index('python "$SCRIPT"')
assert "BT_RULES='" not in TEXT["backtest"]          # the old quoted paste is gone
# every manifest says what kind of result it is; a backtest also records its data window
assert '--result-type BACKTEST --data-days-ago "$BT_DAYS" "$BT_TO"' in TEXT["backtest"]
assert "--result-type RESEARCH" in TEXT["analysis"]

# 3. input checks: what the workflows accept and refuse
good = {"BT_DAYS": "180", "BT_TO": "0", "BT_ALL": "0", "BT_LONG": "1", "BT_MVE": "0", "BT_MAKERFEE": "0",
        "BT_WIDE": "0", "BT_TRADES": "1", "BT_MAX_SPREAD": "", "BT_RULES": ""}
assert ri.check_backtest(good) == []
assert ri.check_backtest(dict(good, BT_MAX_SPREAD="5", BT_RULES='{"weather": {"yes": [2, 10]}}')) == []
for k, v in (("BT_DAYS", "180; curl x"), ("BT_DAYS", ""), ("BT_TO", "$(id)"), ("BT_TRADES", "yes"),
             ("BT_ALL", "1 && id"), ("BT_MAX_SPREAD", "3'; id; '"), ("BT_RULES", "'; id; echo '"),
             ("BT_RULES", "[1, 2]"), ("BT_DAYS", "1234567")):
    assert ri.check_backtest(dict(good, **{k: v})), (k, v)

with tempfile.TemporaryDirectory() as root:
    os.makedirs(os.path.join(root, "data", "analysis"))
    open(os.path.join(root, "analyze_world.py"), "w").close()
    open(os.path.join(root, "data", "analysis", "x.py"), "w").close()
    assert ri.check_script("analyze_world.py", root) == []
    assert ri.check_script("data/analysis/x.py", root) == []
    for s in ("missing.py", "../x.py", "/etc/x.py", "x.py; id", "$(id).py", "x.sh", "", "a b.py", "-m.py"):
        assert ri.check_script(s, root), s
    assert ri.check_analysis({"SCRIPT": "analyze_world.py", "PIP": "numpy pandas==2.2"}, root) == []
for p in ("numpy", "numpy pandas>=2", "scipy==1.14.1 x_y"):
    assert ri.check_pip(p) == [], p
for p in ("--index-url http://x y", "-r req.txt", "numpy; id", "numpy $(id)", "a  b", " numpy", "git+https://x"):
    assert ri.check_pip(p), p
assert ri.main(["x", "nope"], {}) == 1
assert ri.main(["x", "backtest"], good) == 0 and ri.main(["x", "backtest"], dict(good, BT_TO="x")) == 1

# 4. run_manifest: folder name, settings, inputs and outputs with SHA-256, only this run's outputs
env = {"GITHUB_SHA": "dc44096179ceabbf", "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ID": "42",
       "GITHUB_REPOSITORY": "o/r", "BT_DAYS": "180", "BT_TO": "0", "BT_RULES": "", "SCRIPT": "a.py",
       "GH_TOKEN": "must-not-appear", "HOME": "/home/x"}
assert rm.folder_name("backtest", "d180-t0", env, 1796601600) == "20261207T0000Z_dc44096_backtest_d180-t0"
assert rm.folder_name("analysis", "a b/c", {}, 1796601600) == "20261207T0000Z_local_analysis_a-b-c"
assert rm.settings(env) == {"BT_DAYS": "180", "BT_TO": "0", "SCRIPT": "a.py"}

with tempfile.TemporaryDirectory() as root:
    git = lambda *a: subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    os.makedirs(os.path.join(root, "data", "research"))
    w = lambda rel, s: open(os.path.join(root, rel), "wb").write(s.encode())
    w("data/backtest_picks.csv", "a,b\n1,2\n")
    w("data/backtest.md", "old\n")
    w("data/research/kept.md", "committed\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    w("data/backtest.md", "new result\n")              # changed by the run
    w("data/research/new.md", "fresh\n")               # created by the run
    cwd = os.getcwd()
    os.chdir(root)
    try:
        run_dir, m = rm.build("backtest", "d180-t0", "runs", ["data/backtest_picks.csv"],
                              ["data/backtest*.md", "data/research"], env=env, now=1796601600,
                              changed_only=True, result_type="BACKTEST",
                              data_range=rm.days_ago_range("180", "0", 1796601600))
        _, m_all = rm.build("backtest", "all", "runs2", [], ["data/backtest*.md", "data/research"],
                            env=dict(env, GITHUB_ACTIONS="true"), now=1796601600, result_type="RESEARCH",
                            asof=1796515200)
        # result_type is required and from the closed list; nothing is written without it
        for bad in (None, "backtest", "MIXED"):
            try:
                rm.build("backtest", "x", "runs3", [], [], env=env, now=1796601600, result_type=bad)
                raise AssertionError(f"result_type {bad!r} accepted")
            except ValueError:
                pass
        assert not os.path.exists("runs3")
        # command line: --data-days-ago, or --data-from/--data-to as UTC timestamps; bad combos refused
        for args in (["--data-days-ago", "0", "180"], ["--data-from", "2026-12-01"],
                     ["--data-from", "2026-12-01", "--data-to", "2026-12-02"],
                     ["--data-from", "2026-12-02T00:00:00Z", "--data-to", "2026-12-01T00:00:00Z"],
                     ["--data-days-ago", "9", "0", "--data-from", "2026-12-01T00:00:00Z",
                      "--data-to", "2026-12-02T00:00:00Z"], ["--result-type", "MIXED"], []):
            argv = ["--kind", "k", "--dest", "runs4"] + (args if args and args[0] == "--result-type"
                                                         else ["--result-type", "OOS"] + args)
            if not args:
                argv = ["--kind", "k", "--dest", "runs4"]           # no --result-type at all
            try:
                rm.main(argv)
                raise AssertionError(f"accepted {argv}")
            except (SystemExit, ValueError):
                pass
        assert rm.main(["--kind", "oos", "--dest", "runs5", "--result-type", "OOS",
                        "--data-from", "2025-12-01T00:00:00Z", "--data-to", "2026-06-01T00:00:00Z"]) == 0
        m_cli = json.load(open(os.path.join("runs5", os.listdir("runs5")[0], "manifest.json"), encoding="utf-8"))
        # --asof: the run's start drives asof_utc and the days-ago window; empty means now; future refused
        assert rm.main(["--kind", "bt", "--dest", "runs6", "--result-type", "BACKTEST",
                        "--data-days-ago", "30", "0", "--asof", "2026-12-07T00:00:00Z"]) == 0
        m_asof = json.load(open(os.path.join("runs6", os.listdir("runs6")[0], "manifest.json"), encoding="utf-8"))
        assert rm.main(["--kind", "bt", "--dest", "runs7", "--result-type", "RESEARCH", "--asof", ""]) == 0
        for bad in ("2026-12-07 00:00", "2999-01-01T00:00:00Z"):
            try:
                rm.main(["--kind", "bt", "--dest", "runs8", "--result-type", "RESEARCH", "--asof", bad])
                raise AssertionError(f"accepted --asof {bad}")
            except (SystemExit, ValueError):
                pass
    finally:
        os.chdir(cwd)
    assert m["result_type"] == "BACKTEST" and m_all["result_type"] == "RESEARCH"
    assert m["data_range_utc"] == {"from": "2026-06-10T00:00:00Z", "to": "2026-12-07T00:00:00Z"}
    assert m["asof_utc"] == "2026-12-07T00:00:00Z" and m_all["asof_utc"] == "2026-12-06T00:00:00Z"
    assert m_all["data_range_utc"] is None
    assert m["environment"] == "pc" and m_all["environment"] == "actions"
    assert m_cli["result_type"] == "OOS"
    assert m_cli["data_range_utc"] == {"from": "2025-12-01T00:00:00Z", "to": "2026-06-01T00:00:00Z"}
    assert m_asof["asof_utc"] == "2026-12-07T00:00:00Z"
    assert m_asof["data_range_utc"] == {"from": "2026-11-07T00:00:00Z", "to": "2026-12-07T00:00:00Z"}
    assert rm.days_ago_range(30, 30, 1796601600)["from"] == "2026-11-07T00:00:00Z"
    assert sorted(m["outputs"]) == ["data/backtest.md", "data/research/new.md"], m["outputs"]
    assert sorted(m_all["outputs"]) == ["data/backtest.md", "data/research/kept.md", "data/research/new.md"]
    assert m["outputs_filter"].startswith("changed") and m_all["outputs_filter"] == "all"
    import hashlib
    assert m["outputs"]["data/backtest.md"] == hashlib.sha256(b"new result\n").hexdigest()
    assert m["inputs"] == {"data/backtest_picks.csv": hashlib.sha256(b"a,b\n1,2\n").hexdigest()}
    assert m["code"] == {"sha": "dc44096179ceabbf", "ref": "refs/heads/main", "repo": "o/r"}
    assert m["github_run"]["id"] == "42" and m["python"] and m["kind"] == "backtest"
    saved = json.load(open(os.path.join(root, run_dir, "manifest.json"), encoding="utf-8"))
    assert saved == m
    assert "must-not-appear" not in open(os.path.join(root, run_dir, "manifest.json")).read()
    # the copies are in the run folder; the originals are untouched
    assert open(os.path.join(root, run_dir, "outputs", "data", "backtest.md")).read() == "new result\n"
    assert open(os.path.join(root, "data", "backtest.md")).read() == "new result\n"

# both workflows stamp the manifest with the run's start, not the packing time
for wf in ("backtest.yml", "analysis.yml"):
    src = open(os.path.join(ROOT, ".github", "workflows", wf)).read()
    assert '--asof "$RUN_START"' in src and "date -u +%Y-%m-%dT%H:%M:%SZ" in src, wf
assert "RUN_START: ${{ needs.check.outputs.start }}" in open(os.path.join(ROOT, ".github", "workflows", "backtest.yml")).read()

print("research workflows ok")

# K-PRIV: while the repo is private, research workflows refuse to run (Actions quota) unless the repository
# variable KALSHI_RESEARCH_ON_ACTIONS is yes; the guard job fails loudly instead of skipping in silence.
GUARD_OK = "if: ${{ !github.event.repository.private || vars.KALSHI_RESEARCH_ON_ACTIONS == 'yes' }}"
GUARD_NO = "if: ${{ github.event.repository.private && vars.KALSHI_RESEARCH_ON_ACTIONS != 'yes' }}"
for name, first in (("backtest", "  check:\n"), ("analysis", "  analyze:\n")):
    t = TEXT[name]
    assert t.count(GUARD_OK) == 1 and t.count(GUARD_NO) == 1, name
    assert first + "    " + GUARD_OK + "\n" in t, name
    assert "  private-repo-guard:\n" in t and "exit 1" in t.split("  private-repo-guard:\n")[1].split("\n\n")[0], name
print("private repo guard ok")
