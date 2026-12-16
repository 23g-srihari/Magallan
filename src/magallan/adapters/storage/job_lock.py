"""Cross-platform non-blocking OS file lock preventing concurrent index writes."""

import os
from pathlib import Path
from types import TracebackType

if os.name == "nt":
    import msvcrt
else:
    import fcntl

JOB_LOCK_FILENAME = "index.lock"


def _lock_fd_nonblocking(fd: int) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    if os.name == "nt":
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined,unused-ignore]


def _unlock_fd(fd: int) -> None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        return


def _read_lock_pid(lock_path: Path) -> int | None:
    try:
        raw = lock_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    for line in raw.splitlines():
        if line.startswith("pid="):
            value = line.removeprefix("pid=").strip()
            if value.isdigit():
                return int(value)
    return None


class WorkspaceJobLock:
    """Advisory non-blocking lock placed beside index.db while indexing runs."""

    def __init__(self, db_path: Path) -> None:
        self._lock_path = db_path.with_name(JOB_LOCK_FILENAME)
        self._fd: int | None = None

    def try_acquire(self) -> bool:
        """Attempt to acquire the workspace job lock without blocking."""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _lock_fd_nonblocking(fd)
        except OSError:
            os.close(fd)
            return False
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"pid={os.getpid()}\n".encode("ascii"))
        except OSError:
            pass
        self._fd = fd
        return True

    def release(self) -> None:
        """Release and close the advisory job lock cleanly."""
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        _unlock_fd(fd)
        try:
            os.close(fd)
        except OSError:
            return

    def __enter__(self) -> bool:
        return self.try_acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def is_workspace_job_active(db_path: Path) -> tuple[bool, int | None]:
    """Return (True, pid) only when another live process holds the workspace lock."""
    lock_path = db_path.with_name(JOB_LOCK_FILENAME)
    if not lock_path.exists():
        return False, None
    probe = WorkspaceJobLock(db_path)
    if probe.try_acquire():
        probe.release()
        return False, None
    return True, _read_lock_pid(lock_path)
