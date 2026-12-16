#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: sudo sh check-worker-systemd-host.sh WORKER_USER" >&2
    exit 2
fi

worker_user=$1
if [ "$(id -u)" -ne 0 ]; then
    echo "Run this check as root so systemd can apply device and network policy." >&2
    exit 1
fi
if [ ! -f /sys/fs/cgroup/cgroup.controllers ]; then
    echo "The host is not using the unified cgroup v2 hierarchy." >&2
    exit 1
fi
for controller in cpu memory pids; do
    if ! grep -qw "$controller" /sys/fs/cgroup/cgroup.controllers; then
        echo "The cgroup v2 $controller controller is unavailable." >&2
        exit 1
    fi
done
if ! id "$worker_user" >/dev/null 2>&1; then
    echo "Worker account must exist and must not be root." >&2
    exit 1
fi
worker_uid=$(id -u "$worker_user")
if [ "$worker_uid" -eq 0 ]; then
    echo "Worker account must exist and must not be root." >&2
    exit 1
fi
if ! getent group kvm >/dev/null 2>&1; then
    echo "The kvm group is unavailable." >&2
    exit 1
fi
host_address=$(hostname -I | awk '{print $1}')
if [ -z "$host_address" ]; then
    echo "The host has no non-loopback IPv4 address to test." >&2
    exit 1
fi

script_dir=$(dirname -- "$0")
script_dir=$(CDPATH= cd -- "$script_dir" && pwd)
probe="$script_dir/worker-systemd-host-probe.py"
if [ ! -f "$probe" ]; then
    echo "Worker host policy probe is unavailable: $probe" >&2
    exit 1
fi

unit="formationai-worker-host-check-$$"
systemd-run \
    --unit="$unit" \
    --wait \
    --pipe \
    --collect \
    --property="User=$worker_user" \
    --property=SupplementaryGroups=kvm \
    --property=DevicePolicy=closed \
    --property='DeviceAllow=/dev/kvm rw' \
    --property='DeviceAllow=/dev/null rw' \
    --property=IPAddressDeny=any \
    --property=IPAddressAllow=127.0.0.0/8 \
    --property=IPAddressAllow=::1/128 \
    --property=MemoryMax=1G \
    --property=MemorySwapMax=0 \
    --property=CPUQuota=100% \
    --property=TasksMax=128 \
    --property=LimitFSIZE=512M \
    /usr/bin/python3 "$probe" "$host_address"
