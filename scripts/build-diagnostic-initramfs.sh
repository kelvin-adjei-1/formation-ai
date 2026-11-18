#!/bin/sh
set -eu

if [ "$#" -ne 2 ]; then
    echo "Usage: sh build-diagnostic-initramfs.sh TRUSTED_ROOTFS_TAR NEW_OUTPUT" >&2
    exit 2
fi
for command in tar cpio gzip find sort touch sha256sum; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing required command: $command" >&2
        exit 1
    fi
done
if [ "$(id -u)" -eq 0 ]; then
    echo "Build the diagnostic initramfs as a non-root user." >&2
    exit 1
fi
case "$1" in /*) ;; *) echo "Root filesystem tar must be an absolute path." >&2; exit 1 ;; esac
case "$2" in /*) ;; *) echo "Output must be an absolute path." >&2; exit 1 ;; esac
if [ ! -f "$1" ] || [ -e "$2" ] || [ -L "$2" ]; then
    echo "Root filesystem tar must exist and output must not already exist." >&2
    exit 1
fi

work=$(mktemp -d /tmp/formationai-debian-build.XXXXXXXX)
output_tmp=
cleanup() {
    cleanup_status=0
    chmod -R u+rwX -- "$work" || cleanup_status=1
    rm -rf -- "$work" || cleanup_status=1
    if [ -n "$output_tmp" ]; then
        rm -f -- "$output_tmp" || cleanup_status=1
    fi
    return "$cleanup_status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
output_tmp=$(mktemp "$(dirname "$2")/.formationai-initramfs.XXXXXXXX")
mkdir "$work/root" "$work/guest"
umask 022
tar --no-same-owner --no-same-permissions -xf "$1" -C "$work/root"
mkdir -p "$work/guest/usr/local" "$work/guest/usr/lib" \
    "$work/guest/dev" "$work/guest/proc" "$work/guest/sys" "$work/guest/tmp"
cp -a "$work/root/init" "$work/root/etc" "$work/root/lib" "$work/root/lib64" "$work/guest/"
cp -a "$work/root/usr/local/bin" "$work/root/usr/local/lib" "$work/guest/usr/local/"
cp -a "$work/root/usr/lib/x86_64-linux-gnu" "$work/guest/usr/lib/"
cp -a "$work/root/usr/lib64" "$work/guest/usr/"
(cd "$work/guest" && find . -exec touch -h -d @0 -- {} +)
(cd "$work/guest" && find . -print0) > "$work/entries"
LC_ALL=C sort -z "$work/entries" > "$work/sorted-entries"
(cd "$work/guest" && cpio --null -o -H newc --reproducible --owner=0:0 \
    < "$work/sorted-entries" > "$work/initramfs.cpio" 2>/dev/null)
gzip -n -9 -c "$work/initramfs.cpio" > "$output_tmp"
ln -- "$output_tmp" "$2"
sha256sum "$2"
