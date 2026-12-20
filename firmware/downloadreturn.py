"""Read-only AB256 USB observations around a separate, read-only DA session."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from firmware import downloadtrace, soak, upgrade
from kernel.mtk import require

HOST = "192.168.77.1"
# No command-line interpolation, installation, AT traffic or reboot.
OBSERVE = r"""set -eu
[ "$(cat /rom/etc/rg500l/model)" = "$(printf 'cellular\ngeneric\n7')" ]
[ "$(cat /tmp/rg500l-resident-state)" = confirmed ]
[ "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29 ]
grep -qw bootslot=a /proc/cmdline
id=$(cat /proc/sys/kernel/random/boot_id)
[ "$(awk '$5=="/tmp"{print $(NF-2)}' /proc/self/mountinfo)" = tmpfs ]
umask 077
tmp=$(mktemp -d /tmp/rg-observe.XXXXXXXX)
trap 'rm -f "$tmp/check" "$tmp/sig"; rmdir "$tmp"' EXIT
for file in /usr/sbin/rg-abhealth /etc/rg500l/abhealth.sig; do
    [ -f "$file" ] && [ ! -L "$file" ]
done
cp /usr/sbin/rg-abhealth "$tmp/check"
cp /etc/rg500l/abhealth.sig "$tmp/sig"
/rom/usr/bin/usign -V -q -p /rom/etc/rg500l/maintenance.pub -m "$tmp/check" -x "$tmp/sig"
chmod 700 "$tmp/check"
health=$("$tmp/check" "$id" --check-download)
"""
NETWORK = r"""changes=$(uci changes)
[ -z "$changes" ]
cfg=$(sha256sum /etc/config/system /etc/config/network /etc/config/dhcp /etc/config/firewall /etc/rg500l/macs)
digest=$(printf '%s\n' "$cfg" | sha256sum)
kernel=$(tr -d '\000' </proc/device-tree/chosen/rg500l,kernel-sha256)
wan=$(ubus call network.interface.wan status)
radio=$(ubus call rg500l status)
[ "$(jsonfilter -s "$wan" -e '@.up')" = true ]
dev=$(jsonfilter -s "$wan" -e '@.l3_device')
[ "$(jsonfilter -s "$radio" -e '@.device')" = "$dev" ]
[ "$(jsonfilter -s "$radio" -e '@.modem')" = ready ]
[ "$(jsonfilter -s "$radio" -e '@.state')" = online ]
[ "$(jsonfilter -s "$radio" -e '@.sim')" = ready ]
rat=$(jsonfilter -s "$radio" -e '@.rat')
[ "$(cat /proc/sys/kernel/random/boot_id)" = "$id" ]
read -r up idle </proc/uptime
"""
OBSERVE += NETWORK + r"""printf '%s %s %s %s %s %s %s\n' "$id" "$up" "$kernel" "${digest%% *}" "$dev" "$rat" "$health"
"""
OBSERVE_AB = r"""set -eu
export PATH=/rom/bin:/rom/sbin:/rom/usr/bin:/rom/usr/sbin
id=$(cat /proc/sys/kernel/random/boot_id)
program=/rom/usr/sbin/rg-ab
"$program" check-download
status=$("$program" status)
slot=$(jsonfilter -s "$status" -e '@.active')
case "$slot" in
    a) root=29 ;;
    b) root=42 ;;
    *) exit 1 ;;
esac
[ "$(cat /sys/class/ubi/ubi0/mtd_num)" = "$root" ]
printf 'ab-%s\000' "$slot" | cmp -s - /proc/device-tree/chosen/rg500l,action
printf '%s\n' "$status"
for offset in 2048 264192 526336 788480; do
    hexdump -v -s "$offset" -n 32 -e '32/1 "%02x" "\n"' /dev/mtd3
done
""" + NETWORK + r"""printf '%s %s %s %s %s %s\n' "$id" "$up" "$kernel" "${digest%% *}" "$dev" "$rat"
"""
HEX = r"[a-f0-9]{64}"
PORT = r"[0-9]+-[0-9]+(?:\.[0-9]+)*"
ROW = re.compile(rf"([a-f0-9]{{8}}-(?:[a-f0-9]{{4}}-){{3}}[a-f0-9]{{12}}) "
                 rf"([0-9]{{1,10}})\.[0-9]{{2}} ({HEX}) ({HEX}) ({soak.CELL}) (11|13) "
                 r"RG-ABHEALTH count=([0-4]) result=checked\n")


ROW_AB = re.compile(ROW.pattern.split(" RG-ABHEALTH")[0] + r"\n")


def _unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate observation field")
    return obj


def valid_pair_evidence(status):
    """New boots report transaction receipts. Only legacy probes counted partitions."""
    if "matched_pairs" not in status:
        return False
    pairs = status["matched_pairs"]
    if "evidence" in status:
        return status["evidence"] == "receipt" and pairs is None
    return type(pairs) is int and (pairs == 16 if status["phase"] == "complete" else 13 <= pairs < 16)


def _ab_sample(sample):
    lines = sample.splitlines(keepends=True)
    require(len(lines) == 6, "missing AB status or control copies")
    status = json.loads(lines[0], object_pairs_hook=_unique)
    require(isinstance(status, dict) and status.get("result") == "ok" and
            type(status.get("model")) is int and status["model"] == 8 and
            status.get("state") == "confirmed" and status.get("trust") == "verified" and
            status.get("active") in ("a", "b") and status.get("phase") in ("complete", "await-return") and
            type(status.get("serial")) is int and 8 <= status["serial"] <= 2147483647 and
            isinstance(status.get("batch"), str) and re.fullmatch("[a-f0-9]{32}", status["batch"]) and
            valid_pair_evidence(status) and
            status.get("reason") == "" and status.get("online_upgrade") is False and
            "pair" in status and status["pair"] is None, "unverified AB status")
    header = lines[1].removesuffix("\n")
    require(lines[1:5] == [header + "\n"] * 4 and re.fullmatch(HEX, header) and
            header.startswith("00414230ffffffff") and header[16:32] == status.get("control"),
            "conflicting AB control records")
    control = bytes.fromhex(header[16:32])
    slot = status["active"]
    own, peer = (control[:4], control[4:]) if slot == "a" else (control[4:], control[:4])
    require(own == bytes((15, own[1], 1, 0)) and own[1] <= 4 and
            peer == bytes((14, peer[1], 1, 0)) and peer[1] <= 3, "unsafe AB control")
    if status["phase"] == "await-return":
        require(slot == "a" and status["serial"] == 8 and peer[1] == 0 and own[1] in (1, 2),
                "unexpected bootstrap state")
    row = ROW_AB.fullmatch(lines[-1])
    require(row and int(row[2]) > 300, "unhealthy AB return")
    return status, header, own[1], row


def usb_port(interface):
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface), "invalid USB interface")
    usb = (Path("/sys/class/net") / interface / "device").resolve(strict=True).parent
    require(re.fullmatch(PORT, usb.name) and (usb / "product").read_text().strip() ==
            "RG500L-EU USB management", "not the dedicated USB management port")
    route = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "get", HOST], timeout=5))
    require(len(route) == 1 and route[0]["dev"] == interface and "gateway" not in route[0],
            "management route is not directly over USB")
    return usb.name


def trust(hosts):
    keys = [s.split() for s in upgrade.read(hosts, 8192).decode("ascii").splitlines()
            if s.strip() and not s.startswith("#")]
    require(all(len(k) == 3 and k[0] == HOST for k in keys), "use the dedicated USB trust store")
    pinned = [k[2] for k in keys if k[1] == "ssh-ed25519"]
    require(len(pinned) == 1, "require exactly one pinned Ed25519 key")
    return hashlib.sha256(pinned[0].encode()).hexdigest()


def observation(record, *, ab=False):
    require(isinstance(record, dict) and set(record) == {"start", "end", "port", "key", "sample"} and
            all(type(record[k]) is int for k in ("start", "end")) and
            0 < record["start"] <= record["end"] <= record["start"] + 180 and
            all(isinstance(record[k], str) for k in ("port", "key", "sample")) and
            re.fullmatch(PORT, record["port"]) and re.fullmatch(HEX, record["key"]),
            "invalid USB record")
    if ab:
        return _ab_sample(record["sample"])
    match = ROW.fullmatch(record["sample"])
    require(match and int(match[2]) >= 300, "unhealthy, unconfirmed or incomplete return")
    return match


def capture_ab(hosts, interface, dest):
    capture(hosts, interface, dest, ab=True)


def capture(hosts, interface, dest, *, ab=False):
    require(not os.path.lexists(dest), "observation already exists")
    port, pin = usb_port(interface), trust(hosts)
    cmd = soak.ssh_command(HOST, hosts, interface, model=True)
    cmd[-1] = OBSERVE_AB if ab else OBSERVE
    start = int(time.time())
    sample = subprocess.check_output([cmd[0], "-o", "HostKeyAlgorithms=ssh-ed25519", *cmd[1:]],
                                     timeout=180).decode("ascii")
    record = dict(start=start, end=int(time.time()), port=port, key=pin, sample=sample)
    observation(record, ab=ab)
    require(usb_port(interface) == port and trust(hosts) == pin, "trust or USB path changed")
    with dest.open("x") as f:
        json.dump(record, f, sort_keys=True)
        f.write("\n")


def correlate(before, after, trace, launched):
    first, last = observation(before), observation(after)
    require(trace["operation"] == "read-pmt-misc" and
            trace["handshake"] in ("brom", "preloader-v3") and
            trace["port"] == before["port"] == after["port"], "wrong transport or operation")
    require(before["end"] < launched < after["start"] and
            after["end"] - before["start"] <= 1800 and
            launched < after["end"] - int(last[2]) <= after["start"] + 1,
            "events do not bracket one reboot")
    require(first[1] != last[1] and before["key"] == after["key"] and
            first[3] == last[3] and first[4] == last[4], "boot, SSH, kernel or configuration mismatch")
    require(int(last[7]) == int(first[7]) + 1, "unexpected counter change, review manually")
    return dict(trace, system_return="observed-confirmed-a", registered_5g=True,
                ccmni_changed=first[5] != last[5], automatic_return="unverified")


def _session(directory):
    console = upgrade.read(directory / "console.log", 8 << 20)
    trace = downloadtrace.report(directory)
    require(console == upgrade.read(directory / "console.log", 8 << 20), "changing console log")
    stamp = re.findall(rb"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+\] "
                       rb"\[0x[0-9a-f]+\] \[info\] +Manifest:", console, re.M)
    require(len(stamp) == 1, "missing session time")
    launched = int(datetime.datetime.fromisoformat(stamp[0].decode()).timestamp())
    return trace, launched


def _load(path):
    return json.loads(upgrade.read(path, 2048), object_pairs_hook=_unique)


def verify(directory, before, after):
    return correlate(_load(before), _load(after), *_session(directory))


def correlate_ab(before, after, trace, launched, pmt, misc):
    """Pure verification of saved observations, parsed DA trace and partition bytes."""
    from kernel import trial
    a, old, count, first = observation(before, ab=True)
    b, new, returned, last = observation(after, ab=True)
    require(trace.get("operation") == "read-pmt-misc" and
            trace.get("handshake") in ("brom", "preloader-v3") and
            type(trace.get("da_reboot_ack")) is bool and
            trace.get("port") == before["port"] == after["port"], "wrong transport or operation")
    require(type(launched) is int and before["end"] < launched < after["start"] and
            after["end"] - before["start"] <= 1800 and
            launched < after["end"] - int(last[2]) <= after["start"] + 1,
            "events do not bracket one reboot")
    require(first[1] != last[1] and before["key"] == after["key"] and
            first[3] == last[3] and first[4] == last[4] and all(a[k] == b[k] for k in ("active", "serial", "batch", "phase")),
            "boot, identity, kernel, configuration or release mismatch")
    index = 9 if a["active"] == "a" else 13
    expected = bytearray.fromhex(old)
    require(a.get("evidence") == b.get("evidence"), "changed status format")
    reset = a.get("evidence") == "receipt" and a["phase"] == "complete"
    expected[index] = 0 if reset else count + 1
    require(returned == expected[index] and new == expected.hex(), "unexpected AB counter or control change")
    require(len(pmt) == 524288 and hashlib.sha256(pmt).hexdigest() == trial.PMT,
            "wrong AB256 PMT")
    require(len(misc) == 1048576 and all(misc[n:n+32].hex() == old
            for n in range(2048, len(misc), 262144)), "DA misc differs from pre-download control")
    return dict(trace, system_return="observed-confirmed-" + a["active"], active=a["active"],
                serial=a["serial"], batch=a["batch"], phase=a["phase"], boot_id=last[1],
                before_boot_id=first[1], control=b["control"], before_control=a["control"],
                registered_5g=True, ccmni_changed=first[5] != last[5], automatic_return="unverified",
                intervention="unverified", public_https="unverified")


def usb_evidence(result, events, start, launched, end):
    """Check independent host observations. Enumeration alone cannot prove unattended return."""
    require(isinstance(events, dict) and set(events) == {"intervention", "events"} and
            type(events["intervention"]) is bool and isinstance(events["events"], list) and
            len(events["events"]) == 3, "missing USB event evidence")
    transport = "0e8d:0003" if result["handshake"] == "brom" else "0e8d:2000"
    previous = start
    for event, kind in zip(events["events"], ("remove", "add", "add")):
        require(isinstance(event, dict) and set(event) == {"time", "port", "action", "usb"} and
                event["port"] == result["port"] and event["action"] == kind and
                type(event["time"]) is int and previous <= event["time"] <= end,
                "unbound USB event")
        previous = event["time"]
    removed, download, returned = events["events"]
    require(removed["usb"] == returned["usb"] == "1d6b:0104" and download["usb"] == transport and
            launched <= removed["time"] and download["time"] < returned["time"],
            "USB enumeration does not match handshake")
    return dict(result, usb_events=events["events"], intervention=events["intervention"],
                automatic_return="intervened" if events["intervention"] else "unverified")


def verify_ab(directory, before, after):
    first, last = _load(before), _load(after)
    trace, launched = _session(directory)
    result = correlate_ab(first, last, trace, launched,
                          upgrade.read(directory / "pmt.bin", 524288),
                          upgrade.read(directory / "misc.bin", 1048576))
    events = directory / "usb-events.json"
    if os.path.lexists(events):
        return usb_evidence(result, _load(events), first["end"], launched, last["start"])
    return result


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    for name, keys in (("capture", ("hosts", "interface", "output")),
                       ("capture-ab", ("hosts", "interface", "output")),
                       ("verify-ab", ("session", "before", "after")),
                       ("verify", ("session", "before", "after"))):
        child = sub.add_parser(name, allow_abbrev=False)
        for key in keys:
            child.add_argument(key, type=str if key == "interface" else lambda s: Path(s).absolute())
    args = parser.parse_args()
    try:
        if args.action == "capture-ab":
            capture_ab(args.hosts, args.interface, args.output)
            print("PASS read-only AB observation saved")
        elif args.action == "verify-ab":
            print(json.dumps(verify_ab(args.session, args.before, args.after), sort_keys=True))
        elif args.action == "capture":
            capture(args.hosts, args.interface, args.output)
            print("PASS read-only A observation saved")
        else:
            print(json.dumps(verify(args.session, args.before, args.after), sort_keys=True))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"STOP: {exc}") from None
