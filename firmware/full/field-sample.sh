#!/bin/sh
# Feed to sh on the device through an already verified management channel.
# The controller owns the output. No hardware identifiers or addresses in clear.
# jshn reads unset optional variables, including JSON_PREFIX.
set -e
. /usr/share/libubox/jshn.sh
board=$(cat /tmp/sysinfo/board_name)
[ "$board" = cyber,rg500l-eu-aa ]
[ ! -e /etc/rg500l-trial ] && [ ! -e /rom/etc/rg500l/simulated ] || exit 1
[ -z "$(uci changes)" ]
[ "$(readlink /overlay/.fs_state)" = 2 ]
[ "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29 ]
[ ! -e /etc/rg500l-restore.failed ]
grep -q '^/dev/ubiblock0_0 /rom squashfs ro,' /proc/mounts
grep -q '^/dev/ubi0_1 /overlay ubifs rw,' /proc/mounts
dt() {
	tr -d '\000' < "/proc/device-tree/chosen/rg500l,$1"
}
[ "$(dt action)" = aonly ]
if [ -f /rom/etc/rg500l/model ]; then
	addresses=$(cat /etc/rg500l/macs)
else
	addresses=$(cd /rom/etc/rg500l && cat eth0 eth1 usb0 host)
fi
set -f
set -- $addresses
set +f
[ "$#" = 4 ]
[ "$3" = "$(cat /sys/class/net/usb0/address)" ]
status=$(ubus call rg500l status)
json_load "$status"
json_get_vars state modem rat device
[ -n "${state:-}" ] && [ -n "${modem:-}" ] || exit 1
json_init
json_add_string board "$board"
json_add_string action aonly
json_add_string boot "$(cat /proc/sys/kernel/random/boot_id)"
for name in kernel root layout; do
	value=$(dt "$name-sha256")
	json_add_string "$name" "$value"
done
json_add_array macs
for mac in "$@"; do
	printf '%s\n' "$mac" | grep -Eq '^[0-9a-f][02468ace](:[0-9a-f]{2}){5}$'
	json_add_string "" "$(printf '%s\n' "$mac" | sha256sum | cut -d' ' -f1)"
done
json_close_array
for name in network firewall dhcp system; do
	exported=$(uci export "$name")
	[ -n "$exported" ]
	json_add_string "$name" "$(printf '%s\n' "$exported" | sha256sum | cut -d' ' -f1)"
done
for key in /etc/dropbear/dropbear_*_host_key; do
	[ -f "$key" ] && [ ! -L "$key" ] || exit 1
done
# Only hash the public half of each server identity.
publics=$(
	for key in /etc/dropbear/dropbear_*_host_key; do
		output=$(dropbearkey -y -f "$key" 2>/dev/null) || exit 1
		printf '%s\n' "$output" | awk '/^(ssh-|ecdsa-)/ {print $1,$2; n++} END {exit n!=1}' || exit 1
	done
)
[ -n "$publics" ]
json_add_string host "$(printf '%s\n' "$publics" | sha256sum | cut -d' ' -f1)"
json_add_string modem "${modem:-}"
json_add_string state "${state:-}"
json_add_string device "${device:-}"
json_add_string rat "${rat:-}"
json_dump
