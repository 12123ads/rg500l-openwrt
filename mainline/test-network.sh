#!/usr/bin/env bash
# Isolate the guest bus and netifd. No network devices, host accounts or modem are mounted.
set -eu
if [[ $0 != /test ]]; then
    root=$(realpath -e "$1")
    exec bwrap --unshare-all --uid 0 --gid 0 --die-with-parent --new-session --clearenv \
        --ro-bind /usr/bin /usr/bin --ro-bind /usr/lib /usr/lib \
        --symlink usr/lib /lib64 --symlink usr/bin /bin \
        --ro-bind "$root" /image --ro-bind "$root/lib" /lib \
        --ro-bind "$root/lib" /guest/lib --ro-bind "$root/usr/lib" /guest/usr/lib \
        --ro-bind "$root/usr/share/libubox" /usr/share/libubox \
        --ro-bind "$(realpath "$0")" /test --tmpfs /tmp --tmpfs /etc --dev /dev --proc /proc \
        --symlink /tmp /var --setenv PATH /tmp/bin:/usr/bin --setenv LANG C \
        --setenv LD_LIBRARY_PATH /usr/lib --chdir /tmp \
        /usr/bin/timeout -k 1 35 /usr/bin/bash /test
fi
mkdir -p /tmp/{bin,run/ubus,.uci,proto} /etc/config /sys/class/net
guest() { local binary=$1; shift; exec qemu-aarch64 -U LD_LIBRARY_PATH -L /guest "/image/$binary" "$@"; }
for binary in sbin/uci usr/bin/jshn bin/ubus; do
    name=$(basename "$binary")
    printf '#!/usr/bin/bash\nexec qemu-aarch64 -U LD_LIBRARY_PATH -L /guest /image/%s "$@"\n' "$binary" > "/tmp/bin/$name"
    chmod +x "/tmp/bin/$name"
done
mkdir -p /tmp/resolv.conf.d
cat >/etc/config/network <<'CFG'
config interface 'wan'
    option proto 'ql_datacall'
    option device 'ccmni'
    option auto '0'
config interface 'lan'
    option proto 'static'
    option device 'eth0'
    option ipaddr '192.168.1.1/24'
    option auto '0'
CFG
cp /image/etc/{passwd,group} /etc/
socket=/tmp/ubus.sock
guest sbin/ubusd -s "$socket" >/tmp/ubus.log 2>&1 &
for i in {1..40}; do
    [[ ! -S $socket ]] || break
    sleep 0.1
done
guest sbin/netifd -s "$socket" -S -l 4 >/tmp/net.log 2>&1 &
for i in {1..60}; do
    if ubus -s "$socket" -t 1 call network.interface.wan status >/tmp/status 2>/dev/null; then
        ubus -s "$socket" call network get_proto_handlers >/tmp/protocols
        if python3 - <<'PY'
import json
with open('/tmp/status') as f:
    status = json.load(f)
with open('/tmp/protocols') as f:
    handlers = json.load(f)
if (status.get('proto') != 'ql_datacall' or not status.get('available')
        or status.get('autostart') or 'ql_datacall' not in handlers):
    raise SystemExit(1)
PY
        then
            echo 'PASS: guest ubusd and netifd registered ql_datacall for WAN (autostart off)'
            exit 0
        fi
    fi
    sleep 0.2
done
tail -n 20 /tmp/ubus.log /tmp/net.log /tmp/status
exit 1
