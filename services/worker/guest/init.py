#!/usr/local/bin/python3
"""Trusted boot-only diagnostic; this guest does not accept or run jobs."""
import ctypes
import os
import platform
import sys
import time

print(
    f"FORMATIONAI_DEBIAN_GUEST_READY arch={platform.machine()} "
    f"python={sys.version_info.major}.{sys.version_info.minor} uid={os.getuid()}",
    flush=True,
)

libc = ctypes.CDLL(None, use_errno=True)
if libc.reboot(0x4321FEDC) != 0:
    print(f"FORMATIONAI_DEBIAN_GUEST_POWEROFF_FAILED errno={ctypes.get_errno()}", flush=True)
    while True:
        time.sleep(60)
