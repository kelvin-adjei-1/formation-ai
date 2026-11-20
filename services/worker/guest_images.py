"""Stage operator-pinned guest images without executing them."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from typing import Iterator

MAX_KERNEL_BYTES = 128 * 1024 * 1024
MAX_INITRAMFS_BYTES = 512 * 1024 * 1024
STAGING_PREFIX = "formationai-guest-"


@dataclass(frozen=True)
class GuestImages:
    kernel: Path
    initramfs: Path


def _copy_verified(source: Path, destination: Path, digest: str, limit: int) -> None:
    if not source.is_absolute():
        raise ValueError("Guest image paths must be absolute.")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Guest image hashes must be lowercase SHA-256.")

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    descriptor = os.open(source, flags)
    with os.fdopen(descriptor, "rb") as image:
        info = os.fstat(image.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Guest image must be a non-empty regular file within the size limit.")
        hasher = hashlib.sha256()
        size = 0
        with destination.open("xb") as staged:
            while chunk := image.read(64 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("Guest image exceeds the size limit.")
                hasher.update(chunk)
                staged.write(chunk)
        if size == 0:
            raise ValueError("Guest image must not be empty.")
        if not hmac.compare_digest(hasher.hexdigest(), digest):
            raise ValueError("Guest image SHA-256 does not match the pinned hash.")
    destination.chmod(0o400)


@contextmanager
def stage_guest_images(
    kernel: Path, kernel_sha256: str, initramfs: Path, initramfs_sha256: str,
    *, workspace_root: Path | None = None,
) -> Iterator[GuestImages]:
    if sys.platform != "linux":
        raise RuntimeError("Guest image staging requires Linux.")
    with tempfile.TemporaryDirectory(
        prefix=STAGING_PREFIX,
        dir=None if workspace_root is None else str(workspace_root),
    ) as directory:
        staged = GuestImages(Path(directory) / "kernel", Path(directory) / "initramfs")
        _copy_verified(kernel, staged.kernel, kernel_sha256, MAX_KERNEL_BYTES)
        _copy_verified(initramfs, staged.initramfs, initramfs_sha256, MAX_INITRAMFS_BYTES)
        yield staged
