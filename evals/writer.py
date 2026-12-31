"""Let only one session on this computer ask, review or publish scored questions at a time.

The operating system holds the lock and frees it when the process ends, so a crash never leaves
it stuck. A free lock says nothing about a question that was interrupted. Its marker does.
"""

import asyncio
import sys
import threading
from contextlib import contextmanager

NAME = "writer.lock"


class Busy(ValueError):
    """Another session is at work, or nobody can tell."""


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


def _task():
    try:
        return asyncio.current_task()
    except RuntimeError:  # No event loop is running in this thread.
        return None


class Owner:
    """Proof of holding the lock. It works only for the thread and the task that hold it.

    Being started by the owner is not enough: a child task or a copied context has to be handed
    this object, and even then `check` turns it away.
    """

    def __init__(self, path):
        self._path = path
        self._thread = threading.get_ident()
        self._task = _task()
        self._active = True
        self._led = False

    def check(self, root):
        if (
            not self._active
            or self._path != root.resolve() / NAME
            or self._thread != threading.get_ident()
            or self._task is not _task()
        ):
            raise Busy("This session doesn't hold the lock. Nothing was sent")

    async def lead(self, work):
        """Pass the lock from ordinary code to the one task that runs `work`, until it ends."""
        if (
            not self._active
            or self._led
            or self._task is not None
            or self._thread != threading.get_ident()
        ):
            work.close()
            raise Busy("This session doesn't hold the lock. Nothing was sent")
        self._led, self._task = True, _task()
        try:
            return await work
        finally:
            self._task = None


@contextmanager
def writing(root, owner=None):
    """Hold the lock from choosing a run until its last file is saved.

    Code that already holds it passes its `owner` on. Everyone else takes the lock or is refused.
    The file stays in place, because deleting it would let two sessions lock two different files.
    """
    if owner is not None:
        owner.check(root)
        yield owner
        return
    path = root.resolve() / NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file = path.open("a+b")
    except OSError:
        raise Busy("The runs folder can't be locked. Nothing was sent") from None
    with file:
        try:
            _lock(file)
        except OSError:
            raise Busy("Another session is at work. Nothing was sent") from None
        owner = Owner(path)
        try:
            yield owner
        finally:
            # A task started here may outlive the lock, so end its permission too.
            owner._active = False
            _unlock(file)
