"""Serialize worker use of private staging and reap leftovers after a crash."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from guest_images import STAGING_PREFIX

LOCK_NAME = ".worker.lock"
WORKER_WORKSPACE_NAME = "formationai-worker-{}"


class WorkerWorkspaceError(RuntimeError):
    pass


def _prepare_root(root):
    if not root.is_absolute():
        raise WorkerWorkspaceError("Worker workspace root must be absolute.")
    try:
        os.mkdir(root, 0o700)
    except FileExistsError:
        pass

    details = os.lstat(root)
    if (
        not stat.S_ISDIR(details.st_mode)
        or details.st_uid != os.geteuid()
        or stat.S_IMODE(details.st_mode) != 0o700
    ):
        raise WorkerWorkspaceError("Worker workspace root is not private and owner-controlled.")
    return root


def _remove_stale_workspaces(root):
    owner = os.geteuid()
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name == LOCK_NAME:
                continue
            details = entry.stat(follow_symlinks=False)
            if (
                not entry.name.startswith(STAGING_PREFIX)
                or not stat.S_ISDIR(details.st_mode)
                or details.st_uid != owner
                or stat.S_IMODE(details.st_mode) != 0o700
            ):
                raise WorkerWorkspaceError("Unexpected object in private worker workspace.")
            shutil.rmtree(entry.path)


@contextmanager
def worker_workspace(root=None):
    if sys.platform != "linux":
        raise WorkerWorkspaceError("Worker workspace recovery requires Linux.")
    import fcntl

    if root is None:
        root = Path(tempfile.gettempdir()) / WORKER_WORKSPACE_NAME.format(os.geteuid())
    else:
        root = Path(root)
    root = _prepare_root(root)

    lock_path = root / LOCK_NAME
    flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        details = os.fstat(descriptor)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != os.geteuid()
            or stat.S_IMODE(details.st_mode) != 0o600
            or details.st_nlink != 1
        ):
            raise WorkerWorkspaceError("Worker workspace lock is not private and owner-controlled.")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise WorkerWorkspaceError("Another worker already owns the workspace lock.") from error
        try:
            _remove_stale_workspaces(root)
            yield root
        finally:
            try:
                _remove_stale_workspaces(root)
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)
