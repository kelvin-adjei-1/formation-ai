#!/usr/bin/env python3
"""Check the already-running fixed-fixture systemd service without changing it."""
import subprocess
import sys
import time


UNIT = "formationai-worker.service"
PROPERTIES = ("LoadState", "ActiveState", "SubState", "MainPID", "NRestarts",
              "NeedDaemonReload", "Result", "User", "Group", "SupplementaryGroups",
              "DevicePolicy", "DeviceAllow", "IPAddressDeny", "IPAddressAllow",
              "ProtectSystem", "ProtectHome", "InaccessiblePaths",
              "NoNewPrivileges", "MemoryMax", "MemorySwapMax", "TasksMax",
              "LimitFSIZE", "CPUQuotaPerSecUSec", "CapabilityBoundingSet",
              "AmbientCapabilities", "ProtectKernelTunables", "ProtectKernelModules",
              "ProtectKernelLogs", "ProtectControlGroups", "ProtectClock",
              "ProtectHostname", "ProtectProc", "ProcSubset", "RestrictSUIDSGID",
              "RestrictRealtime", "RestrictNamespaces", "LockPersonality",
              "SystemCallArchitectures", "RestrictAddressFamilies", "LimitNOFILE",
              "LimitCORE")
SAMPLES = 4
INTERVAL_SECONDS = 5
EXPECTED_PROPERTIES = {
    "User": "formationai-worker",
    "Group": "formationai-worker",
    "SupplementaryGroups": "kvm",
    "DevicePolicy": "closed",
    "ProtectSystem": "strict",
    "ProtectHome": "yes",
    "NoNewPrivileges": "yes",
    "MemoryMax": str(1024 * 1024 * 1024),
    "MemorySwapMax": "0",
    "TasksMax": "128",
    "LimitFSIZE": str(512 * 1024 * 1024),
    "CPUQuotaPerSecUSec": "1s",
    "CapabilityBoundingSet": "",
    "AmbientCapabilities": "",
    "ProtectKernelTunables": "yes",
    "ProtectKernelModules": "yes",
    "ProtectKernelLogs": "yes",
    "ProtectControlGroups": "yes",
    "ProtectClock": "yes",
    "ProtectHostname": "yes",
    "ProtectProc": "invisible",
    "ProcSubset": "pid",
    "RestrictSUIDSGID": "yes",
    "RestrictRealtime": "yes",
    "RestrictNamespaces": "yes",
    "LockPersonality": "yes",
    "SystemCallArchitectures": "native",
    "LimitNOFILE": "1024",
    "LimitCORE": "0",
}
REQUIRED_LIST_VALUES = {
    "InaccessiblePaths": (
        "/run/docker.sock", "/var/run/docker.sock", "/var/lib/docker",
    ),
}


def read_service():
    command = [
        "systemctl", "show", UNIT, "--no-pager",
        "--property=" + ",".join(PROPERTIES),
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
    properties = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in PROPERTIES:
            raise ValueError("Unexpected systemd response.")
        if key in properties:
            if key != "DeviceAllow":
                raise ValueError("Unexpected systemd response.")
            properties[key] += " " + value
            continue
        properties[key] = value
    if properties.keys() != set(PROPERTIES):
        raise ValueError("Incomplete systemd response.")
    if (
        not properties["MainPID"].isascii() or not properties["MainPID"].isdigit()
        or not properties["NRestarts"].isascii() or not properties["NRestarts"].isdigit()
    ):
        raise ValueError("Invalid systemd process or restart count.")
    for key, expected in EXPECTED_PROPERTIES.items():
        if properties[key] != expected:
            raise ValueError(f"Worker service hardening is not applied: {key}.")
    if set(properties["IPAddressDeny"].split()) != {"0.0.0.0/0", "::/0"}:
        raise ValueError("Worker service hardening is not applied: IPAddressDeny.")
    if set(properties["IPAddressAllow"].split()) != {"127.0.0.0/8", "::1/128"}:
        raise ValueError("Worker service hardening is not applied: IPAddressAllow.")
    if set(properties["RestrictAddressFamilies"].split()) != {"AF_UNIX", "AF_INET", "AF_INET6"}:
        raise ValueError("Worker service hardening is not applied: RestrictAddressFamilies.")
    devices = properties["DeviceAllow"].split()
    if len(devices) % 2:
        raise ValueError("Worker service hardening is not applied: DeviceAllow.")
    entries = set(zip(devices[::2], devices[1::2]))
    required_devices = {("/dev/kvm", "rw"), ("/dev/null", "rw")}
    if not required_devices <= entries or not entries <= required_devices | {("char-rtc", "r")}:
        raise ValueError("Worker service hardening is not applied: DeviceAllow.")
    for key, required_values in REQUIRED_LIST_VALUES.items():
        if not set(required_values) <= set(properties[key].split()):
            raise ValueError(f"Worker service hardening is not applied: {key}.")
    return properties


def check_service():
    first = None
    for sample in range(SAMPLES):
        state = read_service()
        if state["NeedDaemonReload"] != "no":
            raise ValueError("Systemd reports that a daemon reload is needed.")
        if (state["LoadState"] != "loaded" or state["ActiveState"] != "active"
                or state["SubState"] != "running" or state["Result"] != "success"
                or int(state["MainPID"]) == 0):
            raise ValueError("Worker service is not loaded and running successfully.")
        identity = (state["MainPID"], state["NRestarts"])
        if first is None:
            first = identity
        elif identity != first:
            raise ValueError("Worker service restarted or changed process during observation.")
        if sample < SAMPLES - 1:
            time.sleep(INTERVAL_SECONDS)
    print("PASS: worker service stayed running with expected systemd hardening for 15 seconds.")
    print("This does not verify API polling, effective KVM access, or job execution.")


def main():
    try:
        check_service()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        if isinstance(error, (OSError, subprocess.SubprocessError)):
            print("Worker service check failed: unable to query systemd.", file=sys.stderr)
        else:
            print(f"Worker service check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
