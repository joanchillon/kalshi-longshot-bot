"""Kapp sheet Apps Script (deploy/sheet/kapp_sheet.gs): static checks, offline. The script itself runs only in
Google Apps Script; here we check it keeps the token out of the code and reads the files the sync writes."""
import os, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(ROOT, "deploy", "sheet", "kapp_sheet.gs"), encoding="utf-8").read()
code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)                    # drop block comments
code = "\n".join(l.split("//")[0] if "://" not in l else l for l in code.split("\n"))

# the token only comes from Script properties, never from the code
assert "PropertiesService.getScriptProperties().getProperty('GH_TOKEN')" in code
assert not re.search(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}", src), "token-like string in the script"
# the token is never logged or written to the sheet
assert "Logger.log" not in code and "console." not in code
for line in code.split("\n"):
    bare = re.sub(r"'[^']*'", "''", line)           # string literals out: only the variable counts
    uses = re.findall(r"(?<![!\w.])token\b", bare)
    if uses and ("status.push" in bare or "setValue" in bare or "Error(" in bare):
        raise AssertionError("token may reach the sheet or an error message: " + line.strip())
# the only place the token value goes is the Authorization header
assert "Authorization: 'Bearer ' + token" in code

# reads the four CSVs the sync writes, through the contents API, raw, without throwing on HTTP errors
files = re.search(r"var FILES = \[([^\]]*)\]", code).group(1)
names = re.findall(r"'([a-z_]+)'", files)
assert names == ["info_summary", "info_types", "info_daily", "picks_sheet"], names
for n in names:
    assert os.path.exists(os.path.join(ROOT, "data", n + ".csv")), n
assert "var REPO = 'joanchillon/kalshi-longshot-bot';" in code
assert "https://api.github.com/repos/' + REPO + '/contents/data/' + name + '.csv'" in code
assert "'application/vnd.github.raw'" in code and "muteHttpExceptions: true" in code
assert "if (code !== 200)" in code

# a failed file keeps the previous data: the tab is only written after a complete download
fn = code[code.index("function refreshKapp"):code.index("function fetchCsv_")]
assert fn.index("fetchCsv_(") < fn.index("writeTab_(")
assert "catch (e)" in fn and "previous data kept" in fn
assert "LockService.getScriptLock()" in fn and "releaseLock" in fn
# CSV text can never become a formula
assert """if (/^[=+\\-@]/.test(v)) return "'" + v;""" in code
# writeTab_ writes the new rows before clearing anything, and never empties the whole tab
wt = code[code.index("function writeTab_"):code.index("function writeStatus_")]
assert "clearContents()" not in wt
assert wt.index("setValues(rows)") < wt.index("clearContent()")
# one hourly trigger, older copies removed
assert "everyHours(1)" in code and "deleteTrigger" in code

# brackets balance (cheap syntax sanity check; strings and regexes here hold no brackets that unbalance)
stripped = re.sub(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|/\^[^/\n]*/", "", code)
for a, b in ("()", "[]", "{}"):
    assert stripped.count(a) == stripped.count(b), (a, stripped.count(a), stripped.count(b))

print("sheet script ok")
