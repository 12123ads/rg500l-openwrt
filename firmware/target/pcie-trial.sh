#!/bin/sh
# Explicit maintenance operation. Only a single-port signed ROM includes this entry.
set -eu
umask 077

die() { echo "$*" >&2; exit 1; }
port=${1:-}
case "$port" in
	0) host=11280000.pcie; phy=11e40000.phy0; domains="pextp_d_2lx1_phy pextp_d_2lx1";;
	1) host=11288000.pcie; phy=11e60000.phy1; domains="pextp_r_2lx1_phy pextp_r_2lx1";;
	2) host=11290000.pcie; phy=11e80000.phy2; domains="pextp_r_1lx2_0p_phy pextp_r_1lx2";;
	3) host=11298000.pcie; phy=11ea0000.phy3; domains="pextp_r_1lx2_1p_phy pextp_r_1lx2_0p_phy pextp_r_1lx2";;
	*) die "usage: rg-pcie-trial 0|1|2|3";;
esac
[ "$#" = 1 ] || die "one port required"
plat=/sys/bus/platform
pci=/sys/bus/pci
pm=/sys/kernel/debug/pm_genpd
mods=/rom/usr/lib/rg500l-pcie
run=/tmp/rg-pcie-trial-$port
status=$(/rom/usr/sbin/rg-ab status)
[ "$(jsonfilter -s "$status" -e '@.state')" = confirmed ] &&
[ "$(jsonfilter -s "$status" -e '@.phase')" = complete ] || die "release confirmation pending"

domains_off() {
	for domain in $domains; do
		[ "$(cat "$pm/$domain/current_state" 2>/dev/null)" = off-0 ] || return 1
	done
}
empty_bus() { set -- "$pci"/devices/*; [ ! -e "$1" ]; }
override() {
	printf '%s\n' "$2" > "$plat/devices/$1/driver_override" &&
	[ "$(cat "$plat/devices/$1/driver_override")" = "$2" ]
}
clear_override() {
	printf '\n' > "$plat/devices/$1/driver_override" || return 1
	case "$(cat "$plat/devices/$1/driver_override")" in ''|'(null)') return 0;; *) return 1;; esac
}
for device in 11280000.pcie 11288000.pcie 11290000.pcie 11298000.pcie \
	      11e40000.phy0 11e60000.phy1 11e80000.phy2 11ea0000.phy3; do
	case "$device" in
		"$phy"|"$host")
			[ -d "$plat/devices/$device" ] && [ ! -e "$plat/devices/$device/driver" ] ||
				die "selected device absent or bound: $device"
			case "$(cat "$plat/devices/$device/driver_override")" in
				''|'(null)') ;; *) die "existing override: $device";;
			esac;;
		*) [ ! -e "$plat/devices/$device" ] || die "another PCIe port present";;
	esac
done
[ ! -e /sys/module/phy_mtk_pcie ] && [ ! -e /sys/module/pcie_mediatek_gen3 ] &&
[ ! -e "$plat/drivers/mtk-pcie-phy" ] && [ ! -e "$plat/drivers/mtk-pcie-gen3" ] ||
	die "PCIe drivers already present"
domains_off || die "required domains were refused or are not idle"
empty_bus && [ "$(cat "$pci/drivers_autoprobe")" = 1 ] || die "PCI bus already in use"
mkdir "$run" || die "port already attempted this boot"
: > "$run/pending"
# An independently scheduled process can request a normal reboot if the
# caller stalls or cleanup fails. A bus or firmware hard lock can need a physical reset.
sh -c 'sleep 25; if [ -f "$1/pending" ]; then logger -t rg-pcie-trial "cleanup deadline; reboot"; /sbin/reboot; fi' \
	sh "$run" </dev/null >/dev/null 2>&1 &
cleanup() {
	rc=$?
	trap - EXIT HUP INT TERM
	set +e
	failed=0
	for module in pcie_mediatek_gen3 phy_mtk_pcie; do
		if [ -d "/sys/module/$module" ]; then /sbin/rmmod "$module" || failed=1; fi
	done
	for device in "$host" "$phy"; do
		[ ! -e "$plat/devices/$device/driver" ] && clear_override "$device" || failed=1
	done
	if empty_bus; then
		printf '1\n' > "$pci/drivers_autoprobe" &&
			[ "$(cat "$pci/drivers_autoprobe")" = 1 ] || failed=1
	else
		failed=1
	fi
	# genpd detach queues asynchronous power-off work.
	count=0
	while ! domains_off && [ "$count" -lt 20 ]; do sleep 0.1; count=$((count + 1)); done
	domains_off || failed=1
	if [ "$failed" != 0 ]; then
		echo "P$port cleanup incomplete; normal reboot guard remains armed" >&2
		exit 1
	fi
	rm -f "$run/pending"
	echo "P$port modules removed, overrides cleared, PCI autoprobe restored, domains idle"
	exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

override "$phy" rg-pcie-hold
override "$host" rg-pcie-hold
printf '0\n' > "$pci/drivers_autoprobe"
[ "$(cat "$pci/drivers_autoprobe")" = 0 ]
/sbin/insmod "$mods/phy-mtk-pcie.ko"
/sbin/insmod "$mods/pcie-mediatek-gen3.ko"
[ ! -e "$plat/devices/$phy/driver" ] && [ ! -e "$plat/devices/$host/driver" ] ||
	die "unexpected binding during registration"
domains_off || die "domain changed before bind"
override "$phy" mtk-pcie-phy
printf '%s\n' "$phy" > "$plat/drivers/mtk-pcie-phy/bind"
[ "$(basename "$(readlink "$plat/devices/$phy/driver")")" = mtk-pcie-phy ]
echo "P$port PHY bound"
override "$host" mtk-pcie-gen3
printf '%s\n' "$host" > "$plat/drivers/mtk-pcie-gen3/bind"
[ "$(basename "$(readlink "$plat/devices/$host/driver")")" = mtk-pcie-gen3 ]
echo "P$port RC bound"
for fn in "$pci"/devices/*; do
	[ -d "$fn" ] || continue
	printf '%s vendor=%s device=%s class=%s\n' "${fn##*/}" \
		"$(cat "$fn/vendor")" "$(cat "$fn/device")" "$(cat "$fn/class")"
done
