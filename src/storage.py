"""Locks shared by the window, scheduled runs, and the phone companion."""

import os
import time
from contextlib import contextmanager


class ProcessLock:
    """
    A lock that other processes see too.

    The operating system frees it when its holder dies, so a crash or a power
    cut never leaves it stuck.
    """

    def __init__(self, path):
        self.path = path
        self._file = None

    def acquire(self, timeout=0.0, cancelled=None):
        """
        Take the lock, waiting up to `timeout` seconds for another holder.

        Args:
            timeout (float): Seconds to wait before giving up.
            cancelled (callable, optional): Returns True to stop waiting.

        Returns:
            bool: True if the lock is now held by this object.
        """
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        deadline = time.monotonic() + timeout
        file = open(self.path, "a+b")
        while not self._try(file):
            if time.monotonic() >= deadline or (cancelled and cancelled()):
                file.close()
                return False
            time.sleep(0.02)
        self._file = file
        return True

    def release(self):
        """Free the lock. Does nothing if it is not held."""
        file, self._file = self._file, None
        if file is None:
            return
        try:
            self._unlock(file)
        finally:
            file.close()

    @staticmethod
    def _try(file):
        try:
            if os.name == "nt":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    @staticmethod
    def _unlock(file):
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(file.fileno(), fcntl.LOCK_UN)


@contextmanager
def file_lock(path):
    """Serialize file transactions across the GUI, scheduler, and companion."""
    lock = ProcessLock(path + ".lock")
    if not lock.acquire(timeout=5):
        raise TimeoutError("Account storage is temporarily busy.")
    try:
        yield
    finally:
        lock.release()
