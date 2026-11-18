#!/bin/sh
set -eu

for command in busybox cpio qemu-system-x86_64 sudo timeout; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing required command: $command" >&2
        exit 1
    fi
done

if [ ! -c /dev/kvm ]; then
    echo "KVM device is unavailable: /dev/kvm" >&2
    exit 1
fi
if ! sudo -n true; then
    echo "Non-interactive sudo is required for this trusted host check." >&2
    exit 1
fi

kernel="/boot/vmlinuz-$(uname -r)"
if ! sudo -n test -r "$kernel"; then
    echo "The running host kernel is not readable: $kernel" >&2
    exit 1
fi

work=$(mktemp -d /tmp/formationai-kvm-smoke.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$work/bin"
cp "$(command -v busybox)" "$work/bin/busybox"
printf '#!/bin/busybox sh\n/bin/busybox echo FORMATIONAI_KVM_GUEST_BOOT_OK\n/bin/busybox poweroff -f\n' > "$work/init"
chmod 755 "$work/init"
(cd "$work" && printf 'bin\nbin/busybox\ninit\n' | cpio -o -H newc > "$work/initramfs.cpio" 2>/dev/null)

if ! sudo -n timeout 60s qemu-system-x86_64 \
    -machine q35,accel=kvm -cpu host -smp 1 -m 256 \
    -nodefaults -nic none -display none -serial stdio -monitor none \
    -no-reboot -kernel "$kernel" -initrd "$work/initramfs.cpio" \
    -append 'console=ttyS0 quiet panic=-1' </dev/null > "$work/boot.log" 2>&1; then
    cat "$work/boot.log" >&2
    echo "KVM guest boot failed or timed out." >&2
    exit 1
fi

if ! tr -d '\r' < "$work/boot.log" | grep -Fxq FORMATIONAI_KVM_GUEST_BOOT_OK; then
    cat "$work/boot.log" >&2
    echo "KVM guest boot did not produce the expected marker." >&2
    exit 1
fi

echo "PASS: trusted KVM guest booted and shut down without a network device."
