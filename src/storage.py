"""Cross-process serialization for account data in the GUI and scheduler."""

import os
import time
from contextlib import contextmanager


@contextmanager
def file_lock(path):
    """Serialize file transactions across the GUI, scheduler, and companion."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt

            def acquire():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

        else:
            import fcntl

            def acquire():
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        deadline = time.monotonic() + 5
        while True:
            try:
                acquire()
                break
            except OSError as err:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Account storage is temporarily busy.") from err
                time.sleep(0.02)
        try:
            yield
        finally:
            release()
