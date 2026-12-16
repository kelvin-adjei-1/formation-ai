#!/usr/bin/env python3
"""Verify systemd cgroup policy from inside a bounded transient service."""
import ipaddress
import os
from pathlib import Path
import resource
import socket
import sys


CGROUP_ROOT = Path("/sys/fs/cgroup")
EXPECTED_FILE_SIZE_LIMIT = 512 * 1024 * 1024
EXPECTED_MEMORY_MAX = 1024 * 1024 * 1024
EXPECTED_MEMORY_SWAP_MAX = "0"
EXPECTED_TASKS_MAX = "128"


def _read_cgroup_file(cgroup: Path, name: str) -> str:
    return (cgroup / name).read_text(encoding="ascii").strip()


def _current_cgroup() -> Path:
    for line in Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines():
        hierarchy, controllers, group_path = line.split(":", 2)
        if hierarchy == "0" and not controllers:
            path = (CGROUP_ROOT / group_path.lstrip("/")).resolve()
            if path != CGROUP_ROOT and CGROUP_ROOT in path.parents:
                return path
    raise RuntimeError("The process is not in a unified cgroup.")


def _check_resource_limits(cgroup: Path) -> None:
    if _read_cgroup_file(cgroup, "memory.max") != str(EXPECTED_MEMORY_MAX):
        raise RuntimeError("The transient service memory limit is not applied.")
    if _read_cgroup_file(cgroup, "memory.swap.max") != EXPECTED_MEMORY_SWAP_MAX:
        raise RuntimeError("The transient service swap limit is not applied.")
    if _read_cgroup_file(cgroup, "pids.max") != EXPECTED_TASKS_MAX:
        raise RuntimeError("The transient service process limit is not applied.")

    quota, period = map(int, _read_cgroup_file(cgroup, "cpu.max").split())
    if quota <= 0 or period <= 0 or quota != period:
        raise RuntimeError("The transient service CPU quota is not applied.")

    soft_limit, hard_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    if (soft_limit, hard_limit) != (EXPECTED_FILE_SIZE_LIMIT, EXPECTED_FILE_SIZE_LIMIT):
        raise RuntimeError("The transient service file-size limit is not applied.")


def _check_kvm_device() -> None:
    descriptor = os.open("/dev/kvm", os.O_RDWR | os.O_CLOEXEC)
    os.close(descriptor)


def _check_network_policy(host_address: str) -> None:
    if ipaddress.ip_address(host_address).is_loopback:
        raise RuntimeError("The host address must not be a loopback address.")

    loopback = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        loopback.bind(("127.0.0.1", 0))
        loopback.listen(1)
        client = socket.create_connection(loopback.getsockname(), timeout=2)
        accepted, _ = loopback.accept()
        client.close()
        accepted.close()
    finally:
        loopback.close()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind((host_address, 0))
        server.listen(1)
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.settimeout(2)
        try:
            client.connect(server.getsockname())
        except PermissionError:
            return
        except TimeoutError:
            return
        finally:
            client.close()
        accepted, _ = server.accept()
        accepted.close()
    finally:
        server.close()
    raise RuntimeError("Non-loopback connection to the local listener was not denied.")


def main() -> None:
    if len(sys.argv) != 2:
        raise RuntimeError("Provide the host's non-loopback IPv4 address.")
    cgroup = _current_cgroup()
    _check_resource_limits(cgroup)
    print("PASS: systemd memory, CPU, process, and per-file size limits are applied.")
    _check_kvm_device()
    print("PASS: worker account can open /dev/kvm under the device policy.")
    _check_network_policy(sys.argv[1])
    print("PASS: loopback is allowed and non-loopback connections are denied.")


if __name__ == "__main__":
    main()
