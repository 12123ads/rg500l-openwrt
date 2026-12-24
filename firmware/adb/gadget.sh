#!/bin/sh
# Foreground procd worker. A failed ADB start must not strand USB management.
set -eu
udc=$1
mode=$2
at=$3
adb=$4
case "$adb" in 0|1) ;; *) exit 2;; esac
case "$mode" in ecm|ncm|rndis) ;; *) exit 2;; esac
case "$at" in 0|1) ;; *) exit 2;; esac
net=$mode.usb0
base=/sys/kernel/config/usb_gadget/rg
ep=/dev/usb-ffs/adb
pidfile=/tmp/rg500l/adbd.pid
# Network-only setup exits after binding; it has no daemon to supervise.
if [ "$adb" = 0 ]; then
    while [ ! -d "/sys/class/udc/$udc" ]; do sleep 1; done
else
    [ -d "/sys/class/udc/$udc" ] || exit 1
fi
grep -q ' /sys/kernel/config configfs ' /proc/mounts || mount -t configfs configfs /sys/kernel/config
mkdir -p "$base"
cd "$base"

unbind() {
    [ -z "$(cat UDC)" ] || echo "" >UDC
}

remove_acm() {
    [ ! -L configs/c.1/acm.GS0 ] || rm configs/c.1/acm.GS0
    [ ! -d functions/acm.GS0 ] || rmdir functions/acm.GS0
}

setup_network() {
    local old eth0 eth1 usb host
    if [ -L "configs/c.1/$net" ]; then return; fi

    # Prepare the new function before disconnecting an existing composition.
    mkdir -p strings/0x409 configs/c.1 "functions/$net"
    if [ -e /rom/etc/rg500l/model ]; then
        [ -f /tmp/rg500l/management-ready ]
        . /rom/lib/rg500l/config.sh
        rg_macs_ok "$RG_MACS"
        read -r eth0 eth1 usb host <"$RG_MACS"
    else
        usb=$(cat /etc/rg500l/usb0)
        host=$(cat /etc/rg500l/host)
    fi
    echo "$usb" >"functions/$net/dev_addr"
    echo "$host" >"functions/$net/host_addr"
    if [ "$mode" = rndis ]; then
        printf RNDIS >"functions/$net/os_desc/interface.rndis/compatible_id"
        printf 5162001 >"functions/$net/os_desc/interface.rndis/sub_compatible_id"
    fi
    unbind
    # RNDIS must be the first function in the configuration.
    remove_acm
    [ ! -L os_desc/c.1 ] || rm os_desc/c.1
    for old in ecm.usb0 ncm.usb0 rndis.usb0; do
        [ "$old" != "$net" ] || continue
        [ ! -L "configs/c.1/$old" ] || rm "configs/c.1/$old"
        [ ! -d "functions/$old" ] || rmdir "functions/$old"
    done
    echo 0x1d6b >idVendor
    echo 0x0104 >idProduct
    echo 'OpenWrt' >strings/0x409/manufacturer
    echo 'RG500L-EU USB management' >strings/0x409/product
    printf '%s' "$usb" | tr -d ':' >strings/0x409/serialnumber
    if [ "$mode" = rndis ]; then
        echo MSFT100 >os_desc/qw_sign
        echo 0xcd >os_desc/b_vendor_code
        echo 1 >os_desc/use
        ln -s configs/c.1 os_desc/
    else
        echo 0 >os_desc/use
    fi
    ln -s "functions/$net" configs/c.1/
}

setup_acm() {
    if [ "$at" = 0 ]; then
        remove_acm
    elif [ ! -L configs/c.1/acm.GS0 ] && [ -x /usr/libexec/rg-usb-at ] &&
         command -v stty >/dev/null && mkdir -p functions/acm.GS0; then
        if [ "$(cat functions/acm.GS0/port_num)" != 0 ] ||
           ! ln -s functions/acm.GS0 configs/c.1/; then
            rmdir functions/acm.GS0
        fi
    fi
}

bind() {
    if echo "$udc" >UDC; then return 0; fi
    # Preserve networking and ADB if the optional serial port exhausts endpoints.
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

setup_network
if [ "$adb" = 0 ]; then
    [ ! -e "$pidfile" ] && [ ! -d functions/ffs.adb ] || exit 1
    if [ "$(cat UDC)" = "$udc" ]; then
        if [ "$at" = 0 ] && [ ! -L configs/c.1/acm.GS0 ]; then exit 0; fi
        if [ "$at" = 1 ] && [ -L configs/c.1/acm.GS0 ]; then exit 0; fi
    fi
    unbind
    setup_acm
    bind
    exit
fi
# Keep an already bound fallback accessible until FunctionFS is ready.
if [ -z "$(cat UDC)" ]; then setup_acm; fi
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
unbind
setup_acm
ln -s functions/ffs.adb configs/c.1/
bind
wait "$pid"
