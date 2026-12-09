"""Minimal msvcrt stand-in for Linux (kalrec), so the third party recorders lip_recorder.py and hourly_wx.py run
unchanged. They only use msvcrt.locking(fd, LK_NBLCK, 1) on recorder.lock to keep a single instance.

install.sh copies this file into the site-packages of /srv/kalrec/venv (root owned), so it is found with
python -I. It is never installed on Windows, where the real msvcrt exists.

locking() takes a whole-file flock() on the descriptor: flock locks belong to the open file, so a second open of
the same file (another process, or the same one) cannot lock it, and the lock goes away when the process dies.
Like the real one, a failed non-blocking lock raises OSError."""
import fcntl

LK_UNLCK = 0     # unlock
LK_LOCK = 1      # lock, waits
LK_NBLCK = 2     # lock, fails at once if taken
LK_RLCK = 3      # like LK_LOCK (on Windows there is no shared lock either)
LK_NBRLCK = 4    # like LK_NBLCK


def locking(fd, mode, nbytes):
    """nbytes is ignored: the whole file is locked (the recorders lock 1 byte of an empty lock file)."""
    if mode == LK_UNLCK:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif mode in (LK_LOCK, LK_RLCK):
        fcntl.flock(fd, fcntl.LOCK_EX)
    elif mode in (LK_NBLCK, LK_NBRLCK):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise PermissionError(13, "Permission denied (locked)") from e
    else:
        raise ValueError(f"unknown locking mode {mode!r}")
