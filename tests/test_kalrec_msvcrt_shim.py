"""kalrec phase 2: the msvcrt shim (tools/recorder/shim/msvcrt.py) gives lip_recorder.py and hourly_wx.py their single
instance lock on Linux: it imports, has the constants they use, a second lock on the same file fails with OSError
(from another open in this process and from another process) and works again once the first is released.
Needs fcntl: on Windows (the PC, where the real msvcrt exists) it is skipped. The CI runs it on Linux."""
import importlib.util, os, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIM = os.path.join(ROOT, "tools", "recorder", "shim", "msvcrt.py")
EXT = os.path.join(ROOT, "tools", "recorder", "external")

# the recorders only use msvcrt.locking with LK_NBLCK; the shim must have at least what they use
for name in ("lip_recorder.py", "hourly_wx.py"):
    src = open(os.path.join(EXT, name), encoding="utf-8").read()
    assert "msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)" in src and "except OSError" in src, name
shim_src = open(SHIM, encoding="utf-8").read()
for const in ("LK_UNLCK", "LK_LOCK", "LK_NBLCK", "LK_RLCK", "LK_NBRLCK", "def locking("):
    assert const in shim_src, const

try:
    import fcntl  # noqa: F401
except ImportError:
    print("skip: no fcntl here (Windows); the shim is only installed on the kalrec VM (Linux)")
    sys.exit(0)

spec = importlib.util.spec_from_file_location("msvcrt_shim", SHIM)
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
lock = os.path.join(tempfile.mkdtemp(), "recorder.lock")
a = open(lock, "a+")
b = open(lock, "a+")
M.locking(a.fileno(), M.LK_NBLCK, 1)
try:
    M.locking(b.fileno(), M.LK_NBLCK, 1)
    raise AssertionError("a second lock on the same file was granted")
except OSError:
    pass

# another process, as the recorder does it (import msvcrt from site-packages: here the shim's folder on sys.path)
child = ("import sys; sys.path.insert(0, sys.argv[1]); import msvcrt\n"
         "f = open(sys.argv[2], 'a+')\n"
         "try:\n    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\nexcept OSError:\n    sys.exit(3)\nsys.exit(0)\n")
run = lambda: subprocess.run([sys.executable, "-I", "-c", child, os.path.dirname(SHIM), lock]).returncode
assert run() == 3, "another process got the lock"
M.locking(a.fileno(), M.LK_UNLCK, 1)
assert run() == 0, "the lock was not released"
M.locking(b.fileno(), M.LK_NBLCK, 1)
a.close(); b.close()
print("ok: msvcrt shim locks once per file, refuses a second lock (same and other process) and releases")
