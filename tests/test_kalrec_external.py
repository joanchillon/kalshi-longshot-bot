"""kalrec phase 1: the two third party recorders are byte for byte the reviewed copies (sha256), SHA256SUMS agrees,
install.sh refuses to install when a hash differs, and git will not touch their line endings."""
import hashlib, os, py_compile, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "tools", "recorder", "external")
EXPECTED = {
    "rec_publica.py": "3b742ee45d4084c38abffdc5031a76650cfeceb5de32fe1daa5070ebc06c5da7",
    "portwatch_rec.py": "0019272e32f70be6ace810eabac7c417110e4b169069adbd3f9b2f0737c80607",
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
print("ok: external recorders match their sha256")
