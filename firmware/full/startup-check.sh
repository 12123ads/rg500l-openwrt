#!/bin/sh
# Run with sh -s -- migrate|upgrade|download on an already authenticated USB
# session. The result concerns restart risk only. No calls to reboot or MTD writers.
set -eu
stop() {
	echo "STOP: $*" >&2
	exit 1
}
case ${1-} in
	migrate|download) steps=2 ;;
	upgrade) steps=1 ;;
	*) stop 'expected migrate, upgrade or download' ;;
esac
[ "$#" -eq 1 ] || stop 'one operation required'
[ "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa ] || stop board
dt=/proc/device-tree
[ -e "$dt/nfi@11005000/nand@0/rg500l,aonly" ] || stop 'A-only marker'
[ "$(tr -d '\000' < "$dt/chosen/rg500l,action")" = aonly ] || stop action
[ "$(tr -d '\000' < "$dt/chosen/rg500l,layout-sha256")" = 2c19fa3e7c00637f273ce84390eda7c947656fdc236eed432264c6f01a929461 ] || stop layout
[ ! -e /tmp/rg500l-full ] && [ ! -L /tmp/rg500l-full ] || stop 'upgrade in progress'
[ ! -e /etc/rg500l-restore.failed ] && [ "$(readlink /overlay/.fs_state)" = 2 ] || stop overlay
awk '{ for(i=1;i<=NF;i++) if ($i ~ /^bootslot=/) { n++; slot=$i } }
      END { exit !(n==1 && slot=="bootslot=a") }' /proc/cmdline || stop slot

healthy() {
	local d="/sys/class/mtd/mtd$1"
	[ "$(cat "$d/name")" = "$2" ] && [ "$(cat "$d/size")" = "$3" ] &&
	[ "$(cat "$d/writesize")" = 4096 ] && [ "$(cat "$d/erasesize")" = 262144 ] &&
	[ -c "/dev/mtd${1}ro" ] || stop geometry
	local flags
	flags=$(cat "$d/flags")
	[ $((flags & 1024)) = 0 ] || stop 'writable control partition'
	for attr in bad_blocks ecc_failures corrected_bits; do
		[ "$(cat "$d/$attr")" = 0 ] || stop "$2: $attr"
	done
}

program() {
	healthy "$@"
	local sha
	sha=$(dd if="/dev/mtd${1}ro" bs=262144 skip=1 count=1 2>/dev/null |
		head -c 228500 | sha256sum)
	[ "${sha%% *}" = 44e0f2f892464987cd42d4cc1631cec6c2845b95a7c1d2bd9dba02a2cc577451 ] ||
		stop "unknown $2 program; separate audit required"
	healthy "$@"
}

program 0 preloader 4194304
program 1 preloader_backup 2097152
healthy 3 misc 1048576
first=
for block in 0 1 2 3; do
	record=$(hexdump -v -s "$((block * 262144 + 2048))" -n 32 -e '1/1 "%02x"' /dev/mtd3ro)
	[ "${#record}" -eq 64 ] || stop 'short control record'
	case "$record" in
		00414230ffffffff0f0[0-6]01000e000100*|\
		00414230ffffffff0f0[0-6]010000000100ffffffffffffffffffffffffffffffff) ;;
		*) stop 'invalid or unconfirmed A record' ;;
	esac
	[ -z "$first" ] || [ "$first" = "$record" ] || stop 'control mirrors differ'
	first=$record
done
healthy 3 misc 1048576
count=${first#00414230ffffffff0f0}
count=${count%"${count#?}"}
echo "confirmed A count=$count copies=4 operation=$1 planned_restarts=$steps"
if [ "$1" = download ]; then
	mode=/sys/bus/platform/drivers/syscon-reboot-mode/10007000.watchdog:reboot-mode/of_node
	binding=valid
	for pair in offset:00000024 mask:0000000f mode-download:00000009; do
		cell=$(hexdump -v -e '1/1 "%02x"' "$mode/${pair%:*}" 2>/dev/null) &&
			[ "$cell" = "${pair#*:}" ] || binding=invalid
	done
	request=unavailable
	if methods=$(ubus -v list system 2>/dev/null) &&
	   printf '%s\n' "$methods" | grep -Eq '^[[:space:]]*"reboot_download":[[:space:]]*\{\}[[:space:]]*$'; then
		request=present
	fi
	# The optional ACM service answers diagnostic queries only. Never send
	# commands to a serial channel or use its presence as handshake evidence.
	acm=unseen
	gadget=/sys/kernel/config/usb_gadget/rg
	for link in "$gadget"/configs/*/*; do
		[ -L "$link" ] && [ -d "$link" ] || continue
		if [ "$(readlink -f "$link")" = "$(readlink -f "$gadget/functions/acm.GS0")" ]; then
			acm=linked
		fi
	done
	echo "download binding=$binding ubus=$request acm=$acm at_download=untested brom=untested"
fi
[ $((count + steps)) -le 5 ] || stop 'a counted restart could enter the preloader slot-switch range'
if [ "$1" = download ]; then
	[ "$binding" = valid ] || stop 'download binding'
	[ "$request" = present ] || stop 'download request unavailable'
fi
echo 'PASS: counter margin only; no operation submitted'
