"""Cross-process file lock (Windows + POSIX) so live_trade.py and guard.py never
write the same state file at the same time.

The OS releases the lock if the process dies, so a crash never leaves a stale lock.
"""

import os
import time
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def _lock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fh):
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh):
        fcntl.flock(fh, fcntl.LOCK_UN)


def lock_path(path):
    return Path(str(path) + ".lock")


@contextmanager
def file_lock(path, timeout=300.0, poll=0.5):
    """Hold '<path>.lock'. Raises TimeoutError if another process keeps it longer than timeout."""
    fh = open(lock_path(path), "a+")
    start = time.monotonic()
    try:
        while True:
            try:
                _lock(fh)
                break
            except OSError:
                if time.monotonic() - start >= timeout:
                    raise TimeoutError(f"{lock_path(path).name} is held by another process")
                time.sleep(poll)
        try:
            yield
        finally:
            _unlock(fh)
    finally:
        fh.close()


def acquire_forever(path):
    """Single-instance lock held until the process exits. Returns the handle or None if taken."""
    fh = open(lock_path(path), "a+")
    try:
        _lock(fh)
        return fh
    except OSError:
        fh.close()
        return None
