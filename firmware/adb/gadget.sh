#!/bin/sh
# Foreground procd worker. A failed ADB start must not strand USB management.
set -eu
udc=$1
ep=/dev/usb-ffs/adb
pidfile=/tmp/rg500l/adbd.pid
cd /sys/kernel/config/usb_gadget/rg
[ -L configs/c.1/ecm.usb0 ]
[ -d "/sys/class/udc/$udc" ] || exit 1

bind() {
    if echo "$udc" >UDC; then return 0; fi
    # A controller with too few endpoints can still offer ECM and ADB.
    [ -L configs/c.1/acm.GS0 ] || return 1
    rm configs/c.1/acm.GS0 || return 1
    rmdir functions/acm.GS0 || return 1
    echo "$udc" >UDC
}

cleanup() {
    set +e
    if [ -L configs/c.1/ffs.adb ]; then
        [ -z "$(cat UDC)" ] || echo "" >UDC
        rm configs/c.1/ffs.adb
    fi
    if [ -n "${pid:-}" ]; then
        kill "$pid" 2>/dev/null
        wait "$pid" 2>/dev/null
    fi
    rm -f "$pidfile"
    if grep -q " $ep functionfs " /proc/mounts; then umount "$ep"; fi
    [ ! -d functions/ffs.adb ] || rmdir functions/ffs.adb
    [ -n "$(cat UDC)" ] || bind
}

trap cleanup EXIT
trap 'exit 0' TERM INT
umask 022
mkdir -p /tmp/rg500l "$ep"
mkdir functions/ffs.adb
# The factory daemon switches to UID/GID 2000 before checking ep0. It
# can otherwise fall back to network ADB instead of registering USB.
mount -t functionfs -o uid=2000,gid=2000,no_disconnect=1 adb "$ep"
[ -e "$ep/ep0" ] || exit 1
# Invoke the loader directly so adb shell children inherit no library override.
/lib/ld-musl-aarch64.so.1 --library-path /usr/lib/rg-adb:/lib /sbin/adbd_usb &
pid=$!
echo "$pid" >"$pidfile"
for attempt in 1 2 3 4 5; do
    kill -0 "$pid" || exit 1
    [ ! -e "$ep/ep2" ] || break
    sleep 1
done
[ -e "$ep/ep2" ] || exit 1
# When procd retries, leave the fallback ECM link up until ADB is ready.
[ -z "$(cat UDC)" ] || echo "" >UDC
ln -s functions/ffs.adb configs/c.1/
bind
wait "$pid"
