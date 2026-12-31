"""Let only one session on this computer ask scored questions at a time.

The operating system holds the lock and frees it when the process ends, so a crash never leaves
it stuck. A free lock says nothing about a question that was interrupted. Its marker does.
"""

import sys
from contextlib import contextmanager
from contextvars import ContextVar

NAME = "writer.lock"
_LEASE = ContextVar("writing", default=None)


class Busy(ValueError):
    """Another session is asking questions, or nobody can tell."""


if sys.platform == "win32":
    import msvcrt

    def _lock(file):
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(file):
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(file):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(file):
        fcntl.flock(file, fcntl.LOCK_UN)


@contextmanager
def writing(root):
    """Hold the lock from choosing a run until its last result is saved.

    Code called inside continues with the same lock. The file stays in place, because deleting it
    would let two sessions lock two different files.
    """
    path = root.resolve() / NAME
    held = _LEASE.get()
    if held and held["path"] == path and held["active"]:
        yield
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file = path.open("a+b")
    except OSError:
        raise Busy("The runs folder can't be locked. Nothing was sent") from None
    with file:
        try:
            _lock(file)
        except OSError:
            raise Busy("Another session is asking questions. Nothing was sent") from None
        lease = {"path": path, "active": True}
        token = _LEASE.set(lease)
        try:
            yield
        finally:
            # A task started here may outlive the lock, so end its permission too.
            lease["active"] = False
            _LEASE.reset(token)
            _unlock(file)
