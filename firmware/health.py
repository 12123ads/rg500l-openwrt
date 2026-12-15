"""Read-only preflight of an already running RG500L-EU. See firmware/HEALTH.md."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from kernel import trial
from . import install, live, soak, ubi

GEOMETRY = {i: trial.GEOMETRY[i] for i in (27, 29, 40, 41, 42)}
GEOMETRY[28] = ("rootfs_sig_a", 0x13500000, 1 << 20)
MIN_WINDOW = 60

# Only request the expensive reads when there is a verified local reference.
# Hash the *logical* volume, never the mutable UBI container or rootfs_data.
HASHES = r"""
if [ "$slot" = a ] && [ "$(value /sys/class/ubi/ubi0/mtd_num)" = 29 ] &&
   [ "$(value /sys/class/ubi/ubi0_0/name)" = rootfs ]; then
    for node in /dev/mtd27ro /dev/mtd28ro /dev/ubiblock0_0; do
        sum=$(sha256sum "$node") || sum=-
        printf 'digest %s\n' "${sum%% *}"
    done
fi
"""

# One fixed BusyBox script per sample. No dynamic commands from the controller.
# Keep cmdline, addresses, nft rules and raw ubus responses on the target.
_COMMON = r"""
set -eu
[ "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa ] || exit 42
value() {
    if [ -r "$1" ] && read -r v < "$1"; then printf '%s\n' "$v"; else echo -; fi
}
check() {
    key=$1
    shift
    if "$@" >/dev/null 2>&1; then echo "$key yes"; else echo "$key no"; fi
}
processes() {
    for svc in "$@"; do pidof "$svc" >/dev/null || return 1; done
}
"""

_LAYOUT = r"""
slot=$(awk '{
    for(i=1;i<=NF;i++) {
        if ($i ~ /^bootslot=/) {n++; s=$i}
        if ($i ~ /^ubi[.]mtd=/) {m++; u=$i}
        if ($i ~ /^rgtest=/) bad=1
    }
} END {
    if (n!=1 || bad || m>1) print "unknown"
    else if (s=="bootslot=a" && (!m || u=="ubi.mtd=29")) print "a"
    else if (s=="bootslot=b" && (!m || u=="ubi.mtd=42")) print "b"
    else print "unknown"
}' /proc/cmdline)
echo "slot $slot"
# OPTIONAL_HASHES
for dir in /etc /rom/etc; do
    file="$dir/rg500l-trial"
    if [ -f "$file" ]; then marker=yes
    elif [ -d "$dir" ] && [ ! -e "$file" ] && [ ! -L "$file" ]; then marker=no
    else marker=unknown; fi
    echo "$dir $marker"
done
awk '$2=="/" || $2=="/rom" || $2=="/overlay" {
    src=$1; fs=$3
    if (src !~ /^(overlay|overlayfs:\/overlay|rootfs|ramfs|tmpfs|\/dev\/ubiblock0_0|ubi0:rootfs_data|\/dev\/ubi0_1)$/) src="other"
    if (fs !~ /^(rootfs|ramfs|tmpfs|squashfs|overlay|ubifs)$/) fs="other"
    flags=""
    n=split($4,a,",")
    for(i=1;i<=n;i++) {
        if (a[i] ~ /^(ro|rw)$/ || a[i] ~ /^(lowerdir|upperdir|workdir)=/) {
            if (a[i] !~ /^(ro|rw|lowerdir=\/(rom)?|upperdir=\/(overlay|ram)\/upper|workdir=\/(overlay|ram)\/work)$/) a[i]="bad"
            flags=flags (flags?",":"") a[i]
        }
    }
    print "mount",src,$2,fs,flags
}' /proc/mounts
u=/sys/class/ubi/ubi0
echo "ubi $(value "$u/mtd_num") $(value "$u/ro_mode") $(value "$u/eraseblock_size")"
for id in 0 1; do
    vol="${u}_$id"
    echo "vol$id $(value "$vol/name") $(value "$vol/corrupted") $(value "$vol/upd_marker")"
done
for d in /sys/class/mtd/mtd[0-9]*; do
    case "$d" in *[!0-9]) continue ;; esac
    num=${d##*/mtd}
    echo "ecc $num $(value "$d/ecc_failures") $(value "$d/corrected_bits") $(value "$d/flags")"
    case "$num" in
        27|28|29|40|41|42)
            echo "mtd$num $(value "$d/name") $(value "$d/offset") $(value "$d/size") $(value "$d/bad_blocks")";;
    esac
done
platform() {
    [ "$(ubus call system board | jsonfilter -e '@.release.target')" = mediatek/mt6890 ] &&
        uname -r | grep -Eq '^6\.18\.67($|-)'
}
"""

_SERVICES = r"""
management() {
    processes procd ubusd rpcd uhttpd netifd dnsmasq dropbear &&
        [ -d /www/luci-static ] && [ -s /etc/uhttpd.crt ] &&
        awk -v lan="$lan" -v usb="$usb" -v usb_only="$usb_only" '
            function socket(ip, a, i) {
                if (split(ip,a,"[.]")!=4 || !a[1] || a[1]==127 || a[1]>=224) return ""
                for (i=1;i<=4;i++) if (a[i] !~ /^[0-9]+$/ || a[i]>255) return ""
                return sprintf("%02X%02X%02X%02X:01BB",a[4],a[3],a[2],a[1])
            }
            $4=="0A" {listen[$2]=1}
            END {
                l=socket(lan); u=socket(usb)
                if (usb_only) exit !(u && (listen["00000000:01BB"] || listen[u]))
                exit !(l && u && l!=u && (listen["00000000:01BB"] || (listen[l] && listen[u])))
            }' /proc/net/tcp
}
address() {
    status=$(ubus call "network.interface.$1" status) || return 1
    [ "$(printf '%s\n' "$status" | jsonfilter -e '@.up')" = true ] &&
        [ "$(printf '%s\n' "$status" | jsonfilter -e '@.l3_device')" = "$2" ] &&
        printf '%s\n' "$status" | jsonfilter -e '@["ipv4-address"][0].address'
}
firewall() {
    for chain in input forward; do
        rules=$(nft -n list chain inet fw4 "$chain") || return 1
        printf '%s\n' "$rules" | grep -Eq "type filter hook $chain .*policy drop;" || return 1
        if [ "$chain" = input ]; then
            printf '%s\n' "$rules" | grep -Eq '^[[:space:]]*iifname "br-lan" jump input_lan( |$)' || return 1
            printf '%s\n' "$rules" | grep -Eq '^[[:space:]]*iifname "usb0" jump input_usb( |$)' || return 1
        fi
    done
}
modem() {
    [ "$(head -c 5 /sys/kernel/ccci/boot)" = md1:4 ] &&
        processes ccci_fsd mtk_netagent ql_netd ql_ril_service atcid
}
"""

_USB = "usb=$(address usb usb0) || usb=''\n"
_WATCHDOG = r"""
w=/sys/class/watchdog/watchdog0
compat="$w/device/of_node/compatible"
wd=unknown
if [ -r "$compat" ] && [ "$(tr '\000' '\n' < "$compat" | head -n 1)" = mediatek,mt6880-wdt ]; then
    wd=$(value "$w/state")
fi
echo "watchdog $wd $(value "$w/timeout")"
"""

_RADIO = r"""
radio=$(ubus call rg500l status) || radio=''
field() { printf '%s\n' "$radio" | jsonfilter -e "$1" || :; }
stage=$(field '@.modem')
case "$stage" in
    starting|unavailable|mounting|nvram|handshake|services|ready|stopped) ;;
    *) stage=unknown ;;
esac
"""

_LOCAL = {
    "management": "check management management\n",
    "usb": 'check usb test -n "$usb"\n',
    "firewall": "check firewall firewall\n",
    "watchdog": _WATCHDOG,
    "modem_services": "check modem_services modem\n",
    "radio": _RADIO,
}

# The resident entry point requires HTTPS on USB independently of LAN.
# The ordinary probe still requires both listeners and reports both networks.
PROBE = _COMMON + _LAYOUT + _SERVICES + r"""
check platform platform
usb_only=0
# OPTIONAL_USB_ONLY
lan=$(address lan br-lan) || lan=''
check lan test -n "$lan"
""" + _USB + "".join(_LOCAL.values()) + r"""
sim=$(field '@.sim')
case "$sim" in ready|locked|absent) ;; *) sim=unknown ;; esac
state=$(field '@.state')
case "$state" in
    offline|online|connecting|RG_SIM_MISSING|RG_SIM_LOCKED|RG_REGISTERING|RG_ROAMING|RG_LINK_LOST|RG_ACTIVATION|RG_NO_APN|RG_BAD_APN) ;;
    *) state=unknown ;;
esac
echo "radio $stage $sim $state"
ubus call network.interface.wan status |
    jsonfilter -e '@.up' -e '@.l3_device' |
    awk 'NR==1 {up=$0} NR==2 {d=$0}
         END {if (up=="false") print "wan down"
              else if (up=="true" && d ~ /^ccmni([0-9]|1[0-9]|20)$/ && NR==2) print "wan",d
              else print "wan unknown"}'
read -r up idle < /proc/uptime
# BusyBox read reads one byte at a time. Some sysctls return EOF at nonzero offsets.
boot=$(cat /proc/sys/kernel/random/boot_id)
taint=$(cat /proc/sys/kernel/tainted)
echo "boot $boot $up $taint"
echo end
"""


def reference(directory):
    """Verify signatures and the initramfs binding before any SSH connection."""
    parts = install.candidate(directory)
    return (install.padded_digest(parts[27], 32 << 20),
            install.padded_digest(parts[28], 1 << 20),
            hashlib.sha256(ubi.root_volume(parts[29], fresh=True)).hexdigest())


def storage(fields, mounts):
    """Classify the mount stack independently of the signature comparison."""
    slot = fields["slot"]
    if slot == "b":
        return "fallback_b"
    markers = fields["/etc"], fields["/rom/etc"]
    if slot != "a":
        return "unknown"
    if (markers[0] == "yes" and mounts.keys() == {"/"} and
            mounts["/"][1] in ("ramfs", "rootfs", "tmpfs") and fields["ubi"].startswith("- ")):
        return "ram_trial"
    if (mounts.keys() != {"/", "/rom", "/overlay"} or
            mounts["/rom"] != ("/dev/ubiblock0_0", "squashfs", ["ro"]) or
            fields["vol0"] != "rootfs 0 0" or fields["vol1"] != "rootfs_data 0 0"):
        return "unknown"
    source, fs, flags = mounts["/"]
    if fs != "overlay" or len(flags) != 4:
        return "unknown"
    upper, kind, mode = mounts["/overlay"]
    if mode != ["rw"]:
        return "unknown"
    if (markers == ("yes", "yes") and fields["ubi"] == "29 1 253952" and
            set(flags) == {"rw", "lowerdir=/rom", "upperdir=/ram/upper", "workdir=/ram/work"}):
        try:
            live.verify_root("\n".join(f"{src} {target} {typ} {','.join(opts)}"
                                       for target, (src, typ, opts) in mounts.items()))
        except ValueError:
            return "unknown"
        return "readonly_trial"
    # fstools mounts the writable layer either with lowerdir=/rom (early.c trial,
    # legacy mount_root) or, on current fstools, as
    # overlayfs:/overlay / overlay rw,noatime,lowerdir=/,upperdir=/overlay/upper,...
    # In both cases / is read-only SquashFS, /rom is the verified ubiblock and the
    # only write layer is rootfs_data. uuid=on and xino=off are not semantic here.
    stack = (source in ("overlay", "overlayfs:/overlay") and kind == "ubifs" and
             upper in ("ubi0:rootfs_data", "/dev/ubi0_1") and
             set(flags) in (
                 {"rw", "lowerdir=/rom", "upperdir=/overlay/upper", "workdir=/overlay/work"},
                 {"rw", "lowerdir=/", "upperdir=/overlay/upper", "workdir=/overlay/work"}))
    if stack and fields["ubi"] == "29 0 253952":
        if markers == ("no", "no"):
            return "ubifs"
        if markers == ("yes", "yes"):
            # Only the resident USB entry point has the additional signed
            # candidate, chosen, preinit and boot control evidence.
            return "ubifs_trial"
    return "unknown"


FLAGS = {"platform", "management", "lan", "usb", "firewall", "modem_services"}
REQUIRED = FLAGS | {"slot", "/etc", "/rom/etc", "ubi", "vol0", "vol1", "watchdog",
                    "radio", "wan", "boot"}
STAGES = {"starting", "unavailable", "mounting", "nvram", "handshake", "services",
          "ready", "stopped", "unknown"}
STATES = {"offline", "online", "connecting", "RG_SIM_MISSING", "RG_SIM_LOCKED",
          "RG_REGISTERING", "RG_ROAMING", "RG_LINK_LOST", "RG_ACTIVATION",
          "RG_NO_APN", "RG_BAD_APN", "unknown"}


def _watchdog(value):
    watchdog, timeout = value.split()
    return watchdog == "active" and bool(re.fullmatch(r"[1-9][0-9]{0,4}", timeout))


def service_probe(waiting):
    """On the same boot, sample only local services that were still starting."""
    soak.check(waiting and waiting <= _LOCAL.keys())
    script = _COMMON + _SERVICES + "usb_only=1\nlan=''\n"
    if waiting & {"management", "usb"}:
        script += _USB
    script += "".join(code for name, code in _LOCAL.items() if name in waiting)
    if "radio" in waiting:
        script += 'echo "radio $stage"\n'
    return script


def services_pending(raw, waiting):
    lines = raw.splitlines()
    soak.check(len(lines) == len(waiting))
    fields = dict(line.split(" ", 1) for line in lines)
    soak.check(fields.keys() == waiting)
    pending = set()
    for key, value in fields.items():
        if key == "watchdog":
            ready = _watchdog(value)
        elif key == "radio":
            soak.check(value in STAGES)
            ready = value == "ready"
        else:
            soak.check(value in ("yes", "no"))
            ready = value == "yes"
        if not ready:
            pending.add(key)
    return pending


def parse(raw, expected, *, resident_policy=None):
    """Reconstruct only known fields. UUID and partition hashes stay private."""
    soak.check(len(raw) <= 16384)
    lines = raw.decode("ascii").splitlines()
    soak.check(lines and lines.pop() == "end")
    fields, mounts, corrected = {}, {}, {}
    digests = []
    writable = set()
    ecc_ok = flags_ok = True
    for line in lines:
        key, _, value = line.partition(" ")
        if key == "mount":
            src, target, fs, opts = value.split()
            soak.check(target in ("/", "/rom", "/overlay") and target not in mounts)
            mounts[target] = src, fs, opts.split(",")
        elif key == "ecc":
            part, failed, bits, flags = value.split()
            n = soak.number(part)
            soak.check(n not in corrected and n < 50)
            corrected[n] = soak.number(bits) if bits != "-" else None
            ecc_ok &= failed == "0" and corrected[n] is not None
            if not re.fullmatch(r"(?:0x[0-9a-fA-F]{1,8}|[0-9]{1,10})", flags):
                flags_ok = False
            elif int(flags, 0) & 0x400:
                writable.add(n)
        elif key == "digest":
            soak.check(re.fullmatch(r"[0-9a-f]{64}|-", value))
            digests.append(value)
        else:
            soak.check(key not in fields and (key in REQUIRED or key in {f"mtd{i}" for i in GEOMETRY}))
            fields[key] = value
    soak.check(REQUIRED <= fields.keys() and fields["slot"] in ("a", "b", "unknown"))
    soak.check(all(fields[k] in ("yes", "no") for k in FLAGS))
    soak.check(len(digests) in (0, 3))
    boot, up, taint = fields["boot"].split()
    soak.check(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot))
    soak.check(re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", up))
    uptime = int(up.replace(".", ""))
    mode = storage(fields, mounts)
    layout = all(fields.get(f"mtd{i}") == f"{name} {offset} {size} 0"
                 for i, (name, offset, size) in GEOMETRY.items())
    if resident_policy is None:
        allowed = {29} if mode in ("ubifs", "ubifs_trial") else set()
    else:
        # Supplied by the caller after binding chosen and misc to the signed
        # candidate. The trial marker alone never identifies a resident boot.
        soak.check(isinstance(resident_policy, (set, frozenset)) and
                   all(type(i) is int and 0 <= i < 50 for i in resident_policy))
        allowed = resident_policy
    stage, sim, state = fields["radio"].split()
    soak.check(stage in STAGES and sim in ("ready", "locked", "absent", "unknown") and state in STATES)
    wan = fields["wan"]
    soak.check(wan in ("down", "unknown") or re.fullmatch(soak.CELL, wan))
    signature = "unverified"
    if (resident_policy is None and expected and fields["slot"] == "a" and
            len(digests) == 3 and "-" not in digests):
        signature = "matched" if tuple(digests) == expected else "mismatch"
    checks = {k: fields[k] == "yes" for k in FLAGS}
    checks.update(layout=layout, kernel_no_oops=not (soak.number(taint) & 128),
                  ecc=ecc_ok and len(corrected) == 50,
                  protection=flags_ok and len(corrected) == 50 and writable == allowed,
                  watchdog=_watchdog(fields["watchdog"]))
    modem_ok = stage == "ready" and checks["modem_services"]
    verified = (mode == "readonly_trial" and signature == "matched" and layout and
                checks["platform"] and checks["protection"] and checks["ecc"])
    report = {"slot": fields["slot"], "storage": mode, "signature": signature,
              "verified_readonly_trial": verified, "checks": checks,
              "modem": {"stage": stage, "self_check": modem_ok},
              "network": {"wan": wan, "sim": sim, "state": state}}
    return boot, uptime, corrected, report


def run(command, expected, samples, interval):
    """One uninterrupted observation. A later good sample cannot erase a fault."""
    soak.check(1 <= samples <= 120 and 15 <= interval <= 60)
    issues = set()
    last = first = None
    span = delta = count = 0
    report = None
    for index in range(samples):
        try:
            if index:
                time.sleep(interval)
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=30 if expected else soak.TIMEOUT)
            now = time.monotonic()
            if result.returncode:
                issues.add("wrong_board" if result.returncode == 42 else "ssh_or_probe")
                break
            boot, up, ecc, report = parse(result.stdout, expected)
        except subprocess.TimeoutExpired:
            issues.add("timeout")
            break
        except (OSError, subprocess.SubprocessError):
            issues.add("transport")
            break
        except ValueError:
            issues.add("invalid_sample")
            break
        except KeyboardInterrupt:
            issues.add("interrupted")
            break

        count += 1
        issues.update(k for k, ok in report["checks"].items() if not ok)
        if not report["modem"]["self_check"]:
            issues.add("modem")
        if report["storage"] != "ubifs":
            issues.add("persistent_root")
        if report["signature"] != "matched":
            issues.add("signature")
        if first is None:
            first = now, up
        if last is not None:
            old_time, old_boot, old_up, old_ecc = last
            dt = now - old_time
            du = (up - old_up) / 100
            if boot != old_boot:
                issues.add("boot_changed")
            if not interval <= dt <= 1.5 * interval:
                issues.add("sampling_gap")
            if du <= 0 or abs(du - dt) > 2:
                issues.add("uptime_discontinuity")
            if old_ecc.keys() != ecc.keys() or any(
                    ecc[n] is not None and old is not None and ecc[n] < old
                    for n, old in old_ecc.items()):
                issues.add("ecc_counter_reset")
        span, delta = now - first[0], (up - first[1]) / 100
        last = now, boot, up, ecc

    if count < 3 or min(span, delta) < MIN_WINDOW:
        issues.add("short_window")
    return {"latest": report, "samples": count, "requested": samples,
            "observed_s": round(span, 2), "uptime_delta_s": delta,
            "resident_candidate": count == samples and not issues,
            "blockers": sorted(issues), "confirmation": "manual_review_required"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="management IPv4 address")
    parser.add_argument("--known-hosts", type=Path, required=True, help="preverified known_hosts")
    parser.add_argument("--bind", help="controller interface")
    parser.add_argument("--candidate", type=Path, help="matching local installation package")
    parser.add_argument("--samples", type=int, default=1, help="1 to 120 (default: snapshot)")
    parser.add_argument("--interval", type=int, default=30, help="15 to 60 seconds between samples")
    args = parser.parse_args(argv)
    try:
        cmd = soak.ssh_command(args.host, args.known_hosts, args.bind)
        expected = reference(args.candidate) if args.candidate else None
        cmd[-1] = PROBE.replace("# OPTIONAL_HASHES", HASHES if expected else "")
        result = run(cmd, expected, args.samples, args.interval)
    except Exception:
        # Do not print exceptions from artifact parsers, path handling or SSH.
        print("Check host, known_hosts, interface, timing and signed candidate.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["resident_candidate"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
