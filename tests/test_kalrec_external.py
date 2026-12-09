"""kalrec phases 1 and 2: the third party recorders are byte for byte the reviewed copies (sha256), SHA256SUMS agrees,
install.sh refuses to install when a hash differs and installs every one (plus the msvcrt shim), git will not touch
their line endings, and the phase 2 units are hardened like phase 1 and point the recorders inside /srv/kalrec."""
import hashlib, os, py_compile, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "tools", "recorder", "external")
EXPECTED = {
    "rec_publica.py": "3b742ee45d4084c38abffdc5031a76650cfeceb5de32fe1daa5070ebc06c5da7",
    "portwatch_rec.py": "0019272e32f70be6ace810eabac7c417110e4b169069adbd3f9b2f0737c80607",
    # phase 2: copies of D:/Research/kalshi/tools/lip_recorder/recorder.py (v2.2) and tools/hourly_wx/recorder.py (v1)
    "lip_recorder.py": "900df4df2b5acc7b0b9cb811cd73c198df5eb21bf16a773dff8bd1012ca0a509",
    "hourly_wx.py": "1324e6011e9e9455eb07b9e7db93c6b0e85c13f222c76d5aa559ba59e24c8b97",
}
for name, want in EXPECTED.items():
    got = hashlib.sha256(open(os.path.join(EXT, name), "rb").read()).hexdigest()
    assert got == want, f"{name}: {got} != {want} (external recorders are never edited here)"
    py_compile.compile(os.path.join(EXT, name), cfile=os.path.join(tempfile.mkdtemp(), "x.pyc"), doraise=True)

sums = {}
for line in open(os.path.join(EXT, "SHA256SUMS"), encoding="ascii"):
    h, n = line.split()
    sums[n] = h
assert sums == EXPECTED, sums
assert sorted(f for f in os.listdir(EXT) if f.endswith(".py")) == sorted(EXPECTED)

inst = open(os.path.join(ROOT, "deploy", "kalrec", "install.sh"), encoding="utf-8").read()
assert "sha256sum -c --strict SHA256SUMS" in inst and "nothing installed" in inst
assert "tools/recorder/external/*.py -text" in open(os.path.join(ROOT, ".gitattributes"), encoding="utf-8").read()
for name in EXPECTED:      # every external is installed, and so is the msvcrt shim the phase 2 ones need on Linux
    assert f"$SRC/tools/recorder/external/{name}" in inst, name
assert '"$SRC/tools/recorder/shim/msvcrt.py" "$SITE/msvcrt.py"' in inst

# the phase 2 recorders take their folders from the environment, and the units set them inside /srv/kalrec
units = os.path.join(ROOT, "deploy", "kalrec", "systemd")
lip = open(os.path.join(units, "kalrec-lip.service"), encoding="utf-8").read()
hwx = open(os.path.join(units, "kalrec-hourly-wx.service"), encoding="utf-8").read()
src = {n: open(os.path.join(EXT, n), encoding="utf-8").read() for n in ("lip_recorder.py", "hourly_wx.py")}
assert 'os.environ.get("LIP_REC_DIR"' in src["lip_recorder.py"] and 'os.environ.get("BOOK_ROOT"' in src["lip_recorder.py"]
assert 'os.environ.get("HWX_DIR"' in src["hourly_wx.py"] and 'os.environ.get("HWX_END"' in src["hourly_wx.py"]
assert "Environment=LIP_REC_DIR=/srv/kalrec/data/lip_recorder" in lip and "Environment=BOOK_ROOT=/srv/kalrec/data/kbook" in lip
assert "Environment=HWX_DIR=/srv/kalrec/data/hourly_wx" in hwx and "Environment=HWX_END=2027-06-01T19:30:00+00:00" in hwx
for u in (lip, hwx):
    for line in ("User=kalrec", "ReadWritePaths=/srv/kalrec", "StartLimitIntervalSec=2h", "StartLimitBurst=3",
                 "Restart=always", "RestartSec=30", "NoNewPrivileges=yes", "ProtectSystem=strict", "MemoryMax=",
                 "ExecCondition=/bin/sh -c '! test -e /srv/kalrec/state/DISK_LOW'",
                 "ExecStart=/srv/kalrec/venv/bin/python -I -u /srv/kalrec/app/external/"):
        assert line in u, line
# after HWX_END the unit is skipped by an ExecCondition (no restart loop), like ALARMA.txt for rec_publica
cond = [x for x in hwx.splitlines() if x.startswith("ExecCondition=") and "HWX_END" in x]
assert len(cond) == 1 and "date -u -d" in cond[0] and "-lt" in cond[0], cond
guard = open(os.path.join(units, "kalrec-diskguard.service"), encoding="utf-8").read()
assert "kalrec-lip.service" in guard and "kalrec-hourly-wx.service" in guard
print("ok: external recorders match their sha256; phase 2 units and shim are installed")
