#!/usr/bin/env bash
# Exercise firmware programs without a USB bus, network, host /etc or host mounts.
set -euo pipefail
fs=$(realpath -e "$1")
me=$(realpath -e "$0")
if [[ "$me" != /smoke || "$1" != /image ]]; then
    exec bwrap --unshare-all --die-with-parent --new-session --clearenv \
        --ro-bind /usr/bin /usr/bin --ro-bind /usr/lib /usr/lib \
        --symlink usr/lib /lib64 --symlink usr/bin /bin \
        --ro-bind "$fs" /image --ro-bind "$fs/lib" /lib \
        --ro-bind "$fs/lib" /guest/lib --ro-bind "$fs/usr/lib" /guest/usr/lib \
        --ro-bind "$fs/usr/share/libubox" /usr/share/libubox \
        --ro-bind "$(dirname "$me")/../mainline/test-call.sh" /test-call.sh \
        --ro-bind "$me" /smoke --tmpfs /tmp --tmpfs /etc --dev /dev --proc /proc \
        --setenv PATH /tmp/bin:/usr/bin --setenv HOME /tmp --setenv LANG C \
        --setenv LD_LIBRARY_PATH /usr/lib --chdir /tmp \
        /usr/bin/timeout -k 1 60 /usr/bin/bash /smoke /image
fi
mkdir -p /etc/{config,nginx} /tmp/{bin,.uci,sysinfo} /mnt/vendor/nvcfg
cp -r /image/etc/{ssl,board.d} /etc/
cp /image/etc/config/{usb,dhcp} /etc/config/
mkdir -p /usr/sbin
ln -s /image/usr/sbin/dnsmasq /usr/sbin/dnsmasq
printf '%s\n' 'mediatek,mt6890' > /tmp/sysinfo/device_name
printf '%s\n' 'mediatek,evb6890v1_64_cpe' > /tmp/sysinfo/board_name
echo RG500L > /tmp/sysinfo/model
for file in mac0 mac1 pcie_mac; do touch "/mnt/vendor/nvcfg/$file"; done
for binary in sbin/uci usr/bin/jshn bin/ubus sbin/logread usr/bin/getrandom usr/bin/openssl; do
    name=$(basename "$binary")
    printf '#!/usr/bin/bash\nexec qemu-aarch64 -U LD_LIBRARY_PATH -L /guest /image/%s "$@"\n' "$binary" > "/tmp/bin/$name"
    chmod +x "/tmp/bin/$name"
done
busy() { qemu-aarch64 -U LD_LIBRARY_PATH -L /guest /image/bin/busybox "$@"; }
for file in /image/etc/{board.d/*,init.d/{usb.init,mipc_wan.init,0mount_all},restart_usb.sh,uci-defaults/98-rg500l,rc.local,diag.sh} /image/usr/sbin/rg500l-check; do
    busy sh -n "$file"
done
for cmd in ubus logread; do
    "$cmd" -h > /tmp/help 2>&1 || :
    grep -qi usage /tmp/help || { cat /tmp/help; exit 1; }
done
test "$(getrandom 16 | wc -c)" -eq 16
test "$(uci -q get usb.config.start_role)" = device
echo 'PASS: AArch64 programs load and target BusyBox parses changed scripts'
# 99_sysinfo uses the last compatible. Only legacy Current uses the OCPU ID.
if ! grep -Eq 'bootslot=[ab]' /image/etc/init.d/zmtk_boot_done; then
busy sh /image/bin/board_detect
busy sh /image/bin/config_generate
if uci -q get network.lan >/dev/null; then
    echo 'OCPU simulation generated LAN; check network.lan separately'
else
    echo 'KNOWN ISSUE: OCPU device_name mediatek,mt6890 has no LAN defaults'
fi
# All of these files are in the sandbox's private tmpfs.
rm -f /etc/board.json /etc/board-base.json /tmp/sysinfo/board.json /etc/config/network /etc/config/system /tmp/.uci/*
fi
printf '%s\n' 'cyber,rg500l-eu-aa' > /tmp/sysinfo/device_name
# Exercise the hardware-specific branch separately.
busy sh /image/bin/board_detect
cat /etc/board.json
busy sh /image/bin/config_generate
uci show network
test "$(uci get network.lan.device)" = br-lan
if [ -f /image/etc/uci-defaults/14_rg500l ]; then
    test "$(uci get network.lan.ipaddr)" = 192.168.1.1/24
    busy sh /image/etc/uci-defaults/14_rg500l
else
    test "$(uci get network.lan.ipaddr)" = 192.168.1.1
fi
busy sh /image/etc/uci-defaults/15_odhcpd
test "$(uci get dhcp.lan.interface)" = lan
test "$(uci get dhcp.lan.dhcpv4)" = server
test "$(uci get dhcp.odhcpd.maindhcp)" = 0
test "$(uci -q get dhcp.lan.ignore || echo 0)" = 0
echo 'PASS: dnsmasq DHCPv4 enabled on LAN'
test "$(uci get network.@device[0].name)" = br-lan
test "$(uci get network.@device[0].ports)" = 'eth0 eth1 rndis0'
test "$(uci get network.wan.device)" = ccmni2
! uci -q get network.wan6 >/dev/null
test "$(uci -q get system.led_system.sysfs)" = 5g_evb_wifi_mesh
busy sh /image/etc/uci-defaults/98-rg500l > /tmp/tls.log 2>&1 || { tail -c 900 /tmp/tls.log; exit 1; }
test "$(uci get system.@system[0].hostname)" = RG500L
test "$(uci get system.@system[0].ql_wan_lan_auto_adapt)" = 0
test "$(stat -c %a /etc/nginx/nginx.key)" = 600
openssl x509 -noout -subject -in /etc/nginx/nginx.cer | grep RG500L
echo 'PASS: cyber,rg500l-eu-aa simulation: first-boot LAN, cellular WAN, LED, system defaults and TLS'
# Run the actual APN provisioning branch against simulated SIM and link events.
busy sh -c '
. /image/etc/init.d/mipc_wan.init
mipc_wan_cli() { if [ "$1" = --apn_provision_by_sim ]; then echo "{\"apn\":\"test\",\"plmn\":\"00102\",\"protocol\":\"ipv4\"}"; fi; }
logger() { :; }
ifdown() { :; }
ifup() { :; }
ubus() { :; }
iwpriv() { :; }
if [ -f /image/lib/rg500l/sim.sh ]; then
    . /image/lib/rg500l/sim.sh
    sleep() { :; }
    ifup() { echo "$1" >> /tmp/ifup; }
    mipc_wan_cli() {
        [ "$1" = --apn_provision_by_sim ] || return 0
        if [ ! -f /tmp/sim-ready ]; then touch /tmp/sim-ready; return 0; fi
        echo "{\"apn\":\"test\",\"plmn\":\"00102\",\"protocol\":3}"
    }
    rg500l_provision "old" || exit 1
    rg500l_provision "old" || exit 1
    [ "$(cat /tmp/ifup)" = wan ] || exit 1
else
    check_sim "old"
fi
' 2>/tmp/sim.err || { cat /tmp/sim.err; exit 1; }
if [ -s /tmp/sim.err ]; then cat /tmp/sim.err; exit 1; fi
test "$(uci get network.wan.proto)" = ql_datacall
test "$(uci get network.wan.apn)" = test
test "$(uci get network.@device[0].ports)" = 'eth0 eth1 rndis0'
echo 'PASS: SIM provisioning preserved LAN'
if [ -f /image/etc/rg500l-build ]; then
    test "$(uci -q get usb.adb.service_adb_enable)" = 1
    # Exercise the actual target hexdump with distinguishable control blocks.
    busy sh -ec '
        . /image/etc/init.d/rg500l_trial
        for page in 0 64 128 192; do
            printf "%016d" "$page" | dd of=/dev/mtd3ro bs=1 seek=$((page * 4096 + 2048)) conv=notrunc 2>/dev/null
        done
        for page in 0 64 128 192; do
            expected=$(printf "%016d" "$page" | hexdump -v -e '"'"'1/1 "%02x"'"'"')
            test "$(state "$page")" = "$expected"
        done
    '
    echo 'PASS: USB ADB enabled and trial script reads all four control blocks'
    # Run the installed service with the target shell and UCI, without touching a real UDC.
    for role in device host auto unset invalid; do
        if [[ "$role" = unset ]]; then
            uci -q delete usb.config.start_role
        else
            uci set usb.config.start_role="$role"
        fi
        registered=$(busy sh -ec '
            . /image/etc/init.d/switch_otg_daemon
            sleep() { :; }
            procd_open_instance() { :; }
            procd_set_param() { if [ "$1" = command ]; then echo "$2"; fi; }
            procd_close_instance() { :; }
            start_service
        ')
        if [[ "$role" = auto ]]; then
            test "$registered" = /usr/bin/switch_otg_daemon
        else
            test -z "$registered"
        fi
    done
    uci revert usb
    test "$(uci -q get usb.config.start_role)" = device
    echo 'PASS: only auto mode starts the OTG ID pin monitor'
    mkdir -p /sys/kernel/ccci
    echo 00001 >/sys/kernel/ccci/boot
    printf '#!/usr/bin/bash\nexit 0\n' >/tmp/bin/ql_lan_config.sh
    chmod +x /tmp/bin/ql_lan_config.sh
    sed 's|/proc/bootprof|/tmp/bootprof|g' /lib/netifd/proto/ql_datacall.sh >/tmp/ql_datacall.sh
    busy sh /test-call.sh >/tmp/call.log 2>&1 || { tail -20 /tmp/call.log; exit 1; }
    python3 - <<'CHECK'
import json
with open('/tmp/wan.json') as f:
    data = json.load(f)
assert data['interface'] == 'wan' and data['ifname'] == 'ccmni2' and data['link-up'], data
assert data['ipaddr'][0]['ipaddr'] == '192.0.2.2', data
assert data['ip6addr'][0]['ipaddr'] == '2001:db8::2', data
assert data['routes'][0]['gateway'] == '192.0.2.1' and data['routes'][0]['netmask'] == '0', data
assert data['routes6'][0]['gateway'] == 'fe80::1' and data['routes6'][0]['netmask'] == '0', data
assert set(data['dns']) == {'192.0.2.53', '2001:db8::53'}, data
print('PASS: ql_datacall passed dual-stack addresses, routes and DNS to netifd')
CHECK
fi
# Run a single supervisor iteration over fake configfs, UDC and FunctionFS.
g=/config/usb_gadget/g1
usb=/sys/devices/platform/11201000.usb
mkdir -p "$g"/{configs/b.1,functions/ffs.adb} /sys/class/udc/11201000.usb \
    /dev/usb-ffs/adb "$usb"
ln -s "$g/functions/ffs.adb" "$g/configs/b.1/f2"
try_bind() {
    busy sh -c 'sleep() { exit 0; }; logger() { :; }; . /image/etc/restart_usb.sh'
    test "$(cat "$g/UDC")" = "$1"
}
: > "$g/UDC"
echo device > "$usb/role_mode"
try_bind ""
touch /dev/usb-ffs/adb/ep1 /dev/usb-ffs/adb/ep2
echo host > "$usb/role_mode"
try_bind ""
echo device > "$usb/role_mode"
echo 0 > "$g/functions/ffs.adb/ready"
try_bind ""
echo 1 > "$g/functions/ffs.adb/ready"
try_bind 11201000.usb
rm "$g/functions/ffs.adb/ready"
: > "$g/UDC"
try_bind 11201000.usb
echo already-bound > "$g/UDC"
try_bind already-bound
rm "$g/configs/b.1/f2" /dev/usb-ffs/adb/ep{1,2}
: > "$g/UDC"
try_bind 11201000.usb
echo 'PASS: USB role, delayed endpoints, FunctionFS readiness, existing UDC and ACM-only mode'
