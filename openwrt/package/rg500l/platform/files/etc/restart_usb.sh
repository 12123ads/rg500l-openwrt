#!/bin/sh
# procd supervises adbd separately. Never restart the entire service from here.
g=/config/usb_gadget/g1
ffs=/dev/usb-ffs/adb
udc=11201000.usb
uses_adb=0
for f in "$g"/configs/b.1/f*; do
    [ -L "$f" ] || continue
    case "$(readlink "$f")" in */ffs.adb) uses_adb=1 ;; esac
done

ready() {
    [ -d "/sys/class/udc/$udc" ] || return 1
    local role="/sys/devices/platform/$udc/role_mode"
    [ ! -r "$role" ] || [ "$(cat "$role")" = device ] || return 1
    for role in /sys/class/usb_role/*/role; do
        [ -r "$role" ] || continue
        [ "$(cat "$role")" != host ] || return 1
    done
    [ "$uses_adb" = 1 ] || return 0
    [ -e "$ffs/ep1" ] && [ -e "$ffs/ep2" ] || return 1
    [ ! -r "$g/functions/ffs.adb/ready" ] || [ "$(cat "$g/functions/ffs.adb/ready")" = 1 ]
}

waited=0
while [ -e "$g/UDC" ]; do
    bound=$(cat "$g/UDC") || exit 1
    if [ -n "$bound" ]; then
        waited=0
        sleep 3
        continue
    fi
    if ready && printf '%s\n' "$udc" > "$g/UDC"; then
        logger -t rg500l-usb "bound $udc (ADB=$uses_adb)"
        waited=0
    else
        waited=$((waited + 1))
        [ "$waited" -ne 30 ] || logger -t rg500l-usb "waiting for device role, UDC or FunctionFS endpoints"
    fi
    sleep 1
done
