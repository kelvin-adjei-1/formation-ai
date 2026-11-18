#!/bin/sh
set -eu

for command in busybox cpio python3 qemu-system-x86_64; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing required command: $command" >&2
        exit 1
    fi
done
if [ "$(id -u)" -eq 0 ] || [ ! -r /dev/kvm ] || [ ! -w /dev/kvm ]; then
    echo "Run as a non-root account with read/write access to /dev/kvm." >&2
    exit 1
fi

probe=${1:-"$(dirname "$0")/../services/worker/qemu_probe.py"}
probe=$(realpath "$probe")
kernel="/boot/vmlinuz-$(uname -r)"
work=$(mktemp -d /tmp/formationai-qemu-probe.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM

if [ -r "$kernel" ]; then
    cat "$kernel" > "$work/kernel"
elif command -v sudo >/dev/null 2>&1 && sudo -n test -r "$kernel"; then
    sudo -n cat "$kernel" > "$work/kernel"
else
    echo "The running host kernel is not readable: $kernel" >&2
    exit 1
fi
mkdir "$work/bin" "$work/proc" "$work/sys"
cp "$(command -v busybox)" "$work/bin/busybox"
cat > "$work/init" <<'GUEST'
#!/bin/busybox sh
fail() {
    /bin/busybox echo "FORMATIONAI_QEMU_PROBE_FAILED: $1"
    /bin/busybox poweroff -f
    exit 1
}
/bin/busybox mount -t proc proc /proc || fail "cannot mount proc"
/bin/busybox mount -t sysfs sysfs /sys || fail "cannot mount sysfs"
for class in /sys/bus/pci/devices/*/class; do
    [ -f "$class" ] || continue
    read -r device_class < "$class" || fail "cannot read PCI device class"
    case "$device_class" in
        0x02????) fail "unexpected PCI network device" ;;
    esac
done
[ -d /sys/class/net/lo ] || fail "loopback interface missing"
for interface in /sys/class/net/*; do
    [ "${interface##*/}" = lo ] || fail "unexpected network interface"
done
for disk in /sys/block/*; do
    [ ! -e "$disk/device" ] || fail "unexpected block device"
done
/bin/busybox echo FORMATIONAI_QEMU_PROBE_BOOT_OK
GUEST
cp "$work/init" "$work/init-base"
printf '/bin/busybox poweroff -f\n' >> "$work/init"
chmod 755 "$work/init"
(cd "$work" && printf 'bin\nbin/busybox\nproc\nsys\ninit\n' | cpio -o -H newc > "$work/initramfs.cpio" 2>/dev/null)
cat "$work/init-base" > "$work/init"
printf '/bin/busybox sleep 30\n/bin/busybox poweroff -f\n' >> "$work/init"
(cd "$work" && printf 'bin\nbin/busybox\nproc\nsys\ninit\n' | cpio -o -H newc > "$work/slow-initramfs.cpio" 2>/dev/null)
printf '#!/bin/sh\nexec "%s" "$@" -netdev hubport,id=isolated,hubid=9 -device e1000,netdev=isolated\n' \
    "$(command -v qemu-system-x86_64)" > "$work/qemu-with-test-nic"
chmod 755 "$work/qemu-with-test-nic"

PYTHONDONTWRITEBYTECODE=1 python3 - "$probe" "$work/kernel" "$work/initramfs.cpio" "$work/slow-initramfs.cpio" "$work/qemu-with-test-nic" <<'PY'
import importlib.util
from pathlib import Path
import sys
import threading

spec = importlib.util.spec_from_file_location("qemu_probe", sys.argv[1])
if spec is None or spec.loader is None:
    raise RuntimeError("Cannot load QEMU probe")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
result = module.run_probe(Path(sys.argv[2]), Path(sys.argv[3]))
if result.outcome != "exited" or result.exit_code != 0:
    raise RuntimeError(f"Trusted guest failed: {result.outcome}, {result.exit_code}\n{result.output}")
if "FORMATIONAI_QEMU_PROBE_BOOT_OK" not in result.output.splitlines():
    raise RuntimeError(f"Trusted guest did not produce its boot marker:\n{result.output}")
print("PASS: guest found only loopback, no PCI network device, and no attached block device.")

with_test_nic = module.run_probe(Path(sys.argv[2]), Path(sys.argv[3]), qemu=Path(sys.argv[5]))
if (with_test_nic.outcome != "exited" or with_test_nic.exit_code != 0
        or "FORMATIONAI_QEMU_PROBE_FAILED: unexpected PCI network device" not in with_test_nic.output.splitlines()
        or "FORMATIONAI_QEMU_PROBE_BOOT_OK" in with_test_nic.output.splitlines()):
    raise RuntimeError(f"Guest did not reject the isolated test NIC: {with_test_nic}")
print("PASS: guest detected an isolated test PCI network device.")

slow = Path(sys.argv[4])
timed_out = module.run_probe(Path(sys.argv[2]), slow, timeout=5)
if (timed_out.outcome != "timed_out" or timed_out.exit_code is None
        or timed_out.exit_code >= 0
        or "FORMATIONAI_QEMU_PROBE_BOOT_OK" not in timed_out.output.splitlines()):
    raise RuntimeError(f"Trusted guest timeout failed: {timed_out}")
print("PASS: probe terminated a running trusted guest on timeout.")

cancel = threading.Event()
timer = threading.Timer(5, cancel.set)
timer.start()
try:
    cancelled = module.run_probe(Path(sys.argv[2]), slow, timeout=20, cancel=cancel)
finally:
    timer.cancel()
if (cancelled.outcome != "cancelled" or cancelled.exit_code is None
        or cancelled.exit_code >= 0
        or "FORMATIONAI_QEMU_PROBE_BOOT_OK" not in cancelled.output.splitlines()):
    raise RuntimeError(f"Trusted guest cancellation failed: {cancelled}")
print("PASS: probe terminated a running trusted guest on cancellation.")
PY
