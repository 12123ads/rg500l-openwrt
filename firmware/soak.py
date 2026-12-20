"""Read-only RG500L soak observations from the controller. See firmware/SOAK.md."""
import argparse
from contextlib import contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


REQUIRED = 72 * 3600
TIMEOUT = 10
FIELDS = ("rx_bytes", "rx_packets", "rx_errors", "rx_dropped",
          "tx_bytes", "tx_packets", "tx_errors", "tx_dropped")
CELL = r"ccmni(?:[0-9]|1[0-9]|20)"
REASONS = {"unknown", "watchdog", "panic", "power_on", "reboot"}

# Fixed BusyBox script. Keep command line, netifd status and IRQ labels on the
# device. Never call live.inspect(): it also exercises configuration changes.
PROBE = r"""
set -eu
[ "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa ] || exit 42
mode=unverified
if [ -e /etc/rg500l-trial ]; then
    mode=trial
elif awk '{for (i=1;i<=NF;i++) if ($i ~ /^bootslot=/) {n++; slot=$i}}
          END {exit !(n==1 && slot=="bootslot=a")}' /proc/cmdline &&
     grep -q ' /rom squashfs ro,' /proc/mounts &&
     grep -q ' /overlay ubifs rw,' /proc/mounts &&
     grep -qx 29 /sys/class/ubi/ubi[0-9]*/mtd_num; then
    mode=candidate
fi
reason=$(awk 'BEGIN {r="unknown"}
    {for(i=1;i<=NF;i++) if ($i ~ /^(androidboot[.]bootreason|bootreason|boot_reason)=/) {
        split($i,a,"=")
        if (a[2] ~ /^(watchdog|wdt)$/) r="watchdog"
        if (a[2] ~ /^(panic|kernel_panic)$/) r="panic"
        if (a[2] ~ /^(cold|power_on|powerkey)$/) r="power_on"
        if (a[2] ~ /^(reboot|warm)$/) r="reboot"
    }} END {print r}' /proc/cmdline)
boot=$(cat /proc/sys/kernel/random/boot_id)
read -r up idle < /proc/uptime
# Read the whole sysctl at offset zero, even on BusyBox ash.
taint=$(cat /proc/sys/kernel/tainted)
printf 'boot %s %s %s %s %s\n' "$boot" "$mode" "$reason" "$up" "$taint"
awk '/^MemTotal:/ {t=$2} /^MemAvailable:/ {a=$2} END {print "mem",t,a}' /proc/meminfo
awk '/^intr / {print "intr",$2}' /proc/stat
awk 'tolower($0) ~ /dpmaif|ccif/ {
    tag=(tolower($0) ~ /dpmaif/ ? "dpmaif" : "ccif")
    for (i=2;i<=NF && $i ~ /^[0-9]+$/;i++) count[tag]+=$i
} END {for (t in count) printf "irq %s %.0f\n", t, count[t]}' /proc/interrupts
for d in /sys/class/thermal/thermal_zone[0-9]*; do
    if [ -r "$d/temp" ] && read -r temp < "$d/temp"; then
        printf 'temp %s %s\n' "${d##*/}" "$temp"
    fi
done
for d in /sys/class/mtd/mtd[0-9]*; do
    case "$d" in *[!0-9]) continue ;; esac
    read -r failed < "$d/ecc_failures"
    read -r corrected < "$d/corrected_bits"
    printf 'ecc %s %s %s\n' "${d##*/}" "$failed" "$corrected"
done
for dev in eth0 eth1; do
    read -r carrier < "/sys/class/net/$dev/carrier" || carrier=unknown
    printf 'link %s %s\n' "$dev" "$carrier"
done
awk '{sub(/:/," ")} $1 ~ /^(eth[01]|ccmni([0-9]|1[0-9]|20))$/ {
    print "net",$1,$2,$3,$4,$5,$10,$11,$12,$13
}' /proc/net/dev
ubus call network.interface.wan status |
    jsonfilter -e '@.up' -e '@.l3_device' |
    awk 'NR==1 {up=$1} NR==2 {dev=$1}
         END {if (up=="false") print "wan down"
              else if (up=="true" && dev ~ /^ccmni([0-9]|1[0-9]|20)$/) print "wan",dev
              else print "wan unknown"}'
echo end
"""


def ssh_command(host, hosts, bind=None, *, model=False):
    """Use the dedicated trust store and only the selected authentication method."""
    path = hosts.resolve(strict=True)
    if not re.fullmatch(r"[\w./-]+", str(path)) or not path.is_file() or not path.stat().st_size:
        raise ValueError("invalid known_hosts")
    if bind is not None and not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", bind):
        raise ValueError("invalid bind interface")
    options = [
        "IdentityFile=none",
        "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "VerifyHostKeyDNS=no",
        "GlobalKnownHostsFile=/dev/null", f"UserKnownHostsFile={path}",
        "ClearAllForwardings=yes", "ForwardAgent=no", "ConnectTimeout=5",
    ]
    if model:
        options += ["PubkeyAuthentication=no", "KbdInteractiveAuthentication=no",
                    "PasswordAuthentication=yes", "NumberOfPasswordPrompts=1",
                    "ServerAliveInterval=20", "ServerAliveCountMax=3"]
    else:
        options += ["BatchMode=yes", "PreferredAuthentications=publickey"]
    cmd = ["ssh", "-F", "/dev/null", "-nT"]
    for option in options:
        cmd.extend(("-o", option))
    if bind:
        cmd.extend(("-B", bind))
    return [*cmd, "root@" + str(ipaddress.IPv4Address(host)), PROBE]


@contextmanager
def observation_command(host, hosts, bind, model):
    command = ssh_command(host, hosts, bind, model=model)
    if not model:
        yield command
        return
    if host != "192.168.77.1" or not bind:
        raise ValueError("model observations require a bound USB interface")
    from firmware import WORK
    with tempfile.TemporaryDirectory(dir=WORK, prefix="sm-") as tmp:
        # Keep the UNIX socket path short even with a long build root.
        local = Path(tmp).relative_to(Path.cwd()) / "s"
        if len(os.fsencode(local)) >= 100:
            raise ValueError("control socket path too long")
        base = command[:-2]
        destination = command[-2]
        # OpenSSH prompts on the controlling terminal. Never keep a login secret
        # in argv, in the environment, or in the observation file.
        connect = [*base, "-S", str(local)]
        subprocess.run([*connect, "-MNf", destination], check=True)
        try:
            yield [*connect, "-o", "BatchMode=yes", destination, PROBE]
        finally:
            subprocess.run([*connect, "-O", "exit", destination], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def check(condition):
    if not condition:
        raise ValueError("invalid sample")


def number(s):
    check(re.fullmatch(r"[0-9]{1,20}", s) and int(s) < 2**64)
    return int(s)


def parse(raw):
    """Rebuild from a closed vocabulary. The boot UUID never enters the journal."""
    check(len(raw) <= 32768)
    rows = raw.decode("ascii").splitlines()
    check(rows and rows.pop() == "end")
    single = {}
    groups = {name: {} for name in ("irq", "temp", "ecc", "link", "net")}
    for line in rows:
        tag, *values = line.split()
        if tag in ("boot", "mem", "intr", "wan"):
            check(tag not in single)
            single[tag] = values
            continue
        name, *fields = values
        check(tag in groups and name not in groups[tag])
        if tag == "link":
            value, = fields
            check(name in ("eth0", "eth1") and value in ("0", "1", "unknown"))
            groups[tag][name] = None if value == "unknown" else int(value)
        elif tag == "temp":
            value, = fields
            check(re.fullmatch(r"thermal_zone[0-9]{1,3}", name))
            check(re.fullmatch(r"-?[0-9]{1,6}", value) and -100000 <= int(value) <= 250000)
            groups[tag][name] = int(value)
        elif tag == "irq":
            value, = fields
            check(name in ("ccif", "dpmaif"))
            groups[tag][name] = number(value)
        elif tag == "ecc":
            failed, corrected = fields
            check(re.fullmatch(r"mtd[0-9]{1,3}", name))
            groups[tag][name] = {"failed": number(failed), "corrected_bits": number(corrected)}
        else:
            check(re.fullmatch("eth[01]|" + CELL, name) and len(fields) == len(FIELDS))
            groups[tag][name] = dict(zip(FIELDS, map(number, fields)))

    check(single.keys() == {"boot", "mem", "intr", "wan"})
    boot, mode, reason, up, taint = single["boot"]
    check(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot))
    check(mode in ("trial", "unverified", "candidate") and reason in REASONS)
    check(re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", up))
    total, available = map(number, single["mem"])
    check(0 <= available <= total and total > 0)
    intr, = single["intr"]
    wan, = single["wan"]
    check(wan in ("unknown", "down") or re.fullmatch(CELL, wan) and wan in groups["net"])
    check(groups["link"].keys() == {"eth0", "eth1"} <= groups["net"].keys())
    return boot, {
        "mode": mode, "boot_reason": reason, "uptime_cs": int(up.replace(".", "")),
        "kernel_oops": bool(number(taint) & 128), "mem_total_kib": total,
        "mem_available_kib": available, "interrupts": number(intr), "irq": groups["irq"],
        "temperature_mc": groups["temp"], "ecc": groups["ecc"], "carrier": groups["link"],
        "net": groups["net"], "wan": wan,
    }


def poll(command):
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=TIMEOUT)
        if result.returncode:
            return None, "wrong_board" if result.returncode == 42 else "ssh_or_probe"
        return parse(result.stdout), None
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except (OSError, subprocess.SubprocessError):
        return None, "transport"
    except ValueError:
        return None, "invalid_sample"


class Window:
    """One process, one uninterrupted run. Never join files or restart the clock."""

    def __init__(self, interval, duration):
        if not 15 <= interval <= 300 or duration < 0:
            raise ValueError("invalid timing")
        self.interval = interval
        self.duration = duration
        self.attempts = self.missed = self.reboots = self.wan_outages = 0
        self.failures = set()
        self.issues = set()
        self.first_time = self.last_time = self.first_up = None
        self.last = self.boot = None
        self.wan_active = False

    def observe(self, elapsed, reading, error):
        self.attempts += 1
        # Require fresh two-way traffic at the end, even if netifd still
        # claims the session is up. Idle links need a separate traffic test.
        self.wan_active = False
        row = {"type": "sample", "elapsed_s": elapsed}
        if error:
            self.missed += 1
            self.issues.add("missed_sample")
            return dict(row, error=error)

        boot, data = reading
        events = []
        row.update(data, events=events)
        if data["mode"] != "candidate":
            self.issues.add(data["mode"])
        if data["kernel_oops"]:
            self.failures.add("kernel_oops")
            events.append("kernel_oops")
        if not {"mtd27", "mtd28", "mtd29"} <= data["ecc"].keys():
            self.issues.add("missing_ecc")
        if not data["temperature_mc"]:
            self.issues.add("missing_temperature")
        if None in data["carrier"].values():
            self.issues.add("missing_carrier")
        if data["wan"] == "unknown":
            self.issues.add("unknown_wan")
        if data["wan"] == "down" and (not self.last or self.last["wan"] != "down"):
            self.wan_outages += 1
            events.append("wan_down")

        if not self.last:
            self.first_time, self.first_up = elapsed, data["uptime_cs"]
        elif self.boot != boot:
            self.reboots += 1
            self.failures.add("reboot")
            events.append("reboot")
        else:
            self.compare(data, elapsed - self.last_time, row)
        self.last_time, self.last, self.boot = elapsed, data, boot
        return row

    def compare(self, data, dt, row):
        prev = self.last
        events = row["events"]
        du = (data["uptime_cs"] - prev["uptime_cs"]) / 100
        if dt <= 0 or dt > self.interval * 1.5:
            self.issues.add("sampling_gap")
            events.append("sampling_gap")
        if du <= 0 or abs(dt - du) > TIMEOUT + 1:
            self.issues.add("uptime_discontinuity")
            events.append("uptime_discontinuity")
        for name in ("ecc", "temperature_mc"):
            if data[name].keys() != prev[name].keys():
                self.issues.add("sensor_set_changed")
        for dev in data["ecc"].keys() & prev["ecc"].keys():
            old, new = prev["ecc"][dev], data["ecc"][dev]
            if new["failed"] > old["failed"]:
                self.failures.add("new_uncorrectable_ecc")
                events.append(dev + "_ecc_failure")
            if any(new[k] < old[k] for k in old):
                self.issues.add("ecc_counter_reset")
                events.append(dev + "_ecc_reset")
        for dev in ("eth0", "eth1"):
            if data["carrier"][dev] != prev["carrier"][dev]:
                events.append(dev + "_carrier_changed")
        wan = data["wan"]
        if wan != prev["wan"]:
            events.append("wan_changed")
        if "sampling_gap" in events or "uptime_discontinuity" in events:
            return
        # Do not subtract unrelated devices or interpret a reset as a wrap.
        row["rates_bps"] = {}
        for dev in ("eth0", "eth1", wan):
            if dev not in data["net"] or (dev == wan and wan != prev["wan"]):
                continue
            old, new = prev["net"][dev], data["net"][dev]
            if any(new[k] < old[k] for k in FIELDS):
                events.append(dev + "_counter_reset")
                self.issues.add("network_counter_reset")
                continue
            rates = row["rates_bps"][dev] = {}
            for side in ("rx", "tx"):
                delta = new[side + "_bytes"] - old[side + "_bytes"]
                rates[side] = round(delta * 8 / du, 2)
            if dev == wan:
                self.wan_active = all(new[k] > old[k] for k in
                                      ("rx_bytes", "tx_bytes", "rx_packets", "tx_packets"))

    def summary(self):
        issues = self.issues.copy()
        span = device = 0
        if self.last:
            span = self.last_time - self.first_time
            device = (self.last["uptime_cs"] - self.first_up) / 100
        if self.duration < REQUIRED or span < max(REQUIRED, self.duration):
            issues.add("short_run")
        if span >= REQUIRED and (self.attempts - self.missed - 1) * self.interval < REQUIRED:
            issues.add("too_few_samples")
        if device < REQUIRED:
            issues.add("short_uptime_delta")
        if not self.wan_active:
            issues.add("wan_traffic_unconfirmed")
        status = "failed" if self.failures else "incomplete" if issues else "observed_72h"
        return {
            "type": "summary", "status": status, "m5": "manual_review_required",
            "unmeasured": ["dpmaif_rx_tx_recycle", "end_to_end_loss"],
            "interval_s": self.interval, "requested_s": self.duration, "observed_s": span,
            "uptime_delta_s": None if self.reboots else device,
            "attempts": self.attempts, "missed": self.missed, "reboots": self.reboots,
            "wan_outages": self.wan_outages, "failures": sorted(self.failures),
            "issues": sorted(issues),
        }


def run(command, window, journal):
    def write(record):
        print(json.dumps(record, separators=(",", ":"), sort_keys=True), file=journal, flush=True)

    start = None
    due = 0
    extended = False
    try:
        write({"type": "start", "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "interval_s": window.interval, "requested_s": window.duration,
               "required_s": REQUIRED})
        while True:
            reading, error = poll(command)
            now = time.monotonic()
            if start is None:
                start = now
            elapsed = now - start
            write(window.observe(elapsed, reading, error))
            if error == "wrong_board" or (error and window.attempts == 1):
                break
            if elapsed >= window.duration:
                # The last SSH response may be slower than the first. Allow
                # one more period for /proc/uptime to reach the same boundary.
                if extended or window.failures or window.summary()["issues"] != ["short_uptime_delta"]:
                    break
                extended = True
                due = elapsed + window.interval
            else:
                # Schedule from the first observation. Never backfill a
                # missed deadline with a burst of closely spaced samples.
                due = min(due + window.interval, window.duration)
                if due <= elapsed:
                    window.issues.add("sampling_gap")
                    due = elapsed + window.interval
            time.sleep(max(0, due - (time.monotonic() - start)))
    except KeyboardInterrupt:
        window.issues.add("interrupted")
    report = window.summary()
    write(report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="management IPv4 address")
    parser.add_argument("--known-hosts", required=True, type=Path, help="preverified known_hosts")
    parser.add_argument("--bind", help="optional controller interface")
    parser.add_argument("--model", action="store_true", help="prompt once on the trusted USB connection")
    parser.add_argument("--output", type=Path, required=True, help="new controller JSONL file")
    parser.add_argument("--duration", type=int, default=REQUIRED, help="minimum seconds (0 = one sample)")
    parser.add_argument("--interval", type=int, default=60, help="seconds between polls (15 to 300)")
    args = parser.parse_args(argv)
    try:
        window = Window(args.interval, args.duration)
        with observation_command(args.host, args.known_hosts, args.bind, args.model) as command:
            with open(args.output, "x", encoding="ascii",
                      opener=lambda p, flags: os.open(p, flags, 0o600)) as journal:
                report = run(command, window, journal)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Check host, interface, timing, known_hosts and new output path.", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "observed_72h" else 1


if __name__ == "__main__":
    raise SystemExit(main())
