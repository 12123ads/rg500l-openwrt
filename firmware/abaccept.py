"""Host acceptance for a confirmed AB development boot only."""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.parse

from . import downloadreturn as dr, identity, residentcell, soak

LAN = "192.168.78.1"
NET = Path("/sys/class/net")
USB = Path("/sys/bus/usb/devices")
MANAGER = "/rom/usr/sbin/rg-ab"
_DEADLINE = ContextVar("accept_deadline", default=None)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _checked(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError,
                http.client.HTTPException):
            raise RuntimeError("invalid or unavailable field evidence") from None
    return call


def _run(args, timeout=15):
    deadline = _DEADLINE.get()
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        require(timeout > 0, "readiness deadline expired")
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    require(result.returncode == 0, "field command failed")
    return result.stdout.decode("ascii").replace("\r\n", "\n")


def _secret(*, reject=False):
    value = identity.trial_secret()
    if reject:
        wrong = "rg-ab-invalid-login"
        return wrong + "-2" if value == wrong else wrong
    return value


@contextmanager
def _prompt(ctx, value):
    # One prompt, one pipe. The helper contains only a descriptor path.
    with tempfile.TemporaryDirectory(dir=ctx.run) as directory:
        helper = Path(directory) / "prompt"
        read_fd, write_fd = os.pipe()
        try:
            with os.fdopen(write_fd, "wb") as writer:
                writer.write(value.encode() + b"\n")
            helper.write_text(f"#!/bin/sh\nexec /bin/cat /proc/{os.getpid()}/fd/{read_fd}\n")
            helper.chmod(0o700)
            changes = dict(SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE="force",
                           DISPLAY=":0", LC_ALL="C")
            saved = {key: os.environ.get(key) for key in changes}
            try:
                os.environ.update(changes)
                yield
            finally:
                for key, old in saved.items():
                    if old is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = old
        finally:
            os.close(read_fd)


@contextmanager
def login_env(ctx):
    with _prompt(ctx, _secret()):
        yield


@_checked
def identify(ctx):
    if "RG500L_TRIAL_SECRET" in os.environ:
        _secret()
    root = (USB / ctx.port).resolve(strict=True)
    require(ctx.port == "1-1.4" and root.name == ctx.port and
            (root / "idVendor").read_text().strip() == "1d6b" and
            (root / "idProduct").read_text().strip() == "0104", "wrong development USB")
    interfaces = [p for p in NET.iterdir() if (p / "device").resolve().parent == root]
    require(len(interfaces) == 1 and
            (interfaces[0] / "device/driver").resolve(strict=True).name == "cdc_ether" and
            dr.usb_port(interfaces[0].name) == ctx.port, "ambiguous or indirect ECM")
    return interfaces[0].name


def _lan(usb):
    routes = json.loads(_run(["ip", "-j", "-4", "route", "get", LAN]))
    require(len(routes) == 1 and "gateway" not in routes[0] and "nexthops" not in routes[0],
            "LAN is not directly connected")
    dev = routes[0]["dev"]
    require(dev not in (usb, "lo") and re.fullmatch(r"[\w.-]{1,15}", dev) and
            (NET / dev / "type").read_text().strip() == "1", "invalid LAN interface")
    return dev


def _transport(text, port):
    rows = [line.split() for line in text.splitlines() if line.strip()]
    require(len(rows) == 2 and rows[0] == ["List", "of", "devices", "attached"] and
            rows[1][1:2] == ["device"], "require one online ADB transport")
    attrs = rows[1][2:]
    ids = [x.split(":")[1] for x in attrs if re.fullmatch(r"transport_id:[1-9]\d*", x)]
    require([x for x in attrs if x.startswith("usb:")] == ["usb:" + port] and
            len(ids) == 1 and sum(x.startswith("transport_id:") for x in attrs) == 1,
            "ADB transport is not bound to ECM port")
    return ids[0]


def _connect(ctx):
    dev = identify(ctx)
    tid = _transport(_run(["adb", "devices", "-l"]), ctx.port)
    return dev, ["adb", "-t", tid]


PID = r"""
pid=$(cat /tmp/rg500l/adbd.pid)
case "$pid" in ''|0*|1|*[!0-9]*) exit 1;; esac
tr '\000' '\n' <"/proc/$pid/cmdline" | grep -Fxq /sbin/adbd_usb
"""
READY = r"""set -eu
test -f /tmp/rg500l/management-ready
exec 9</tmp/rg500l-slot.lock
flock -s -n 9
if [ "$(tail -1 /rom/etc/rg500l/release)" = b ]; then
    [ "$(hexdump -v -s 2061 -n 1 -e '1/1 "%02x"' /dev/mtd3ro)" = 00 ]
fi
cat /tmp/rg500l-resident-state /rom/etc/rg500l/release /proc/sys/kernel/random/boot_id
cut -d ' ' -f 1 /proc/uptime
"""
CONTROLS = r"""
for offset in 2048 264192 526336 788480; do
    hexdump -v -s "$offset" -n 32 -e '32/1 "%02x" "\n"' /dev/mtd3
done
"""
PROBE = r"""set -eu
[ "$(id -u)" = 0 ]
printf 'cellular\ngeneric\n8\n' | cmp -s - /rom/etc/rg500l/model
test -f /tmp/rg500l/management-ready
id=$(cat /proc/sys/kernel/random/boot_id)
cat /rom/etc/rg500l/release
slot=$(tail -1 /rom/etc/rg500l/release)
case "$slot" in a) root=29;; b) root=42;; *) exit 1;; esac
[ "$(cat /sys/class/ubi/ubi0/mtd_num)" = "$root" ]
printf 'ab-%s\000' "$slot" | cmp -s - /proc/device-tree/chosen/rg500l,action
/rom/usr/sbin/rg-ab status
""" + CONTROLS + PID + r"""
echo "$pid"
awk '$2 ~ /:15B3$/ && $4=="0A" {bad=1} END {exit bad}' /proc/net/tcp /proc/net/tcp6
[ "$(uci get network.usb.device)" = usb0 ]
[ "$(uci get network.usb.ipaddr)" = 192.168.77.1 ]
[ "$(uci get network.lan.ipaddr)" = 192.168.78.1 ]
[ "$(uci get network.wan.proto)" = rg500l ]
nft -nn list table inet rg_management
echo END_RULES
key=$(dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key)
printf '%s\n' "$key" | awk '$1=="ssh-ed25519"{print $2}'
sha256sum /etc/uhttpd.crt
files=$(sha256sum /etc/rg500l/macs /etc/dropbear/dropbear_*_host_key /etc/uhttpd.key /etc/uhttpd.crt)
printf '%s\n' "$files" | sha256sum
""" + dr.NETWORK + r"""
printf '%s %s %s %s %s %s\n' "$id" "$up" "$kernel" "${digest%% *}" "$dev" "$rat"
"""


def _parse(ctx, slot, raw):
    lines = raw.splitlines()
    manifest = ctx.release[0]
    batch, serial = manifest["batch"], manifest["serial"]
    require(slot in ("a", "b") and lines[:3] == [str(serial), batch, slot] and
            re.fullmatch("[0-9a-f]{32}", batch), "wrong running release")
    status = json.loads(lines[3], object_pairs_hook=dr._unique)
    phase, pairs = status["phase"], status["matched_pairs"]
    require(type(status["model"]) is int and type(status["serial"]) is int and
            status["model"] == 8 and status["result"] == "ok" and status["reason"] == "" and
            status["trust"] == "verified" and status["state"] == "confirmed" and
            status["online_upgrade"] is False and status["pair"] is None and
            status["active"] == slot and status["serial"] == serial and status["batch"] == batch and
            dr.valid_pair_evidence(status) and (phase == "complete" or
            (phase == "await-return" and slot == "a" and serial == 8)),
            "unconfirmed or incomplete release")
    header = lines[4]
    control = header[16:32]
    require(lines[4:8] == [header]*4 and re.fullmatch(dr.HEX, header) and
            header.startswith("00414230ffffffff") and control == status["control"],
            "conflicting control records")
    own, peer = control[:8], control[8:]
    if slot == "b":
        own, peer = peer, own
    require(re.fullmatch("0f0[0-2]0100", own) and peer == "0e000100", "unsafe control state")
    require(re.fullmatch("[1-9][0-9]*", lines[8]) and int(lines[8]) > 1, "bad adbd PID")
    rules = [s.strip() for s in lines[9:-4] if s.strip()]
    require(len(rules) == 10 and rules[:2] == ["table inet rg_management {", "chain input {"] and
            re.fullmatch(r"type filter hook input priority (?:filter - 10|-10); policy accept;", rules[2])
            and rules[3:] == ['iifname "lo" accept', 'iifname "usb0" accept',
                              'iifname "br-lan" accept', 'tcp dport { 22, 80, 443 } drop',
                              '}', '}', 'END_RULES'], "WAN management guard changed")
    key, tls, ident, network = lines[-4:]
    blob = base64.b64decode(key, validate=True)
    require(len(blob) == 51 and blob[:19] == b"\0\0\0\x0bssh-ed25519\0\0\0 " and
            re.fullmatch(dr.HEX + "  /etc/uhttpd.crt", tls) and
            re.fullmatch(dr.HEX + "  -", ident), "invalid management identity")
    row = dr.ROW_AB.fullmatch(network + "\n")
    require(row and row[3] == manifest["slots"][slot]["kernel"], "wrong kernel or radio")
    record = dict(active=slot, serial=serial, batch=batch, control=control, phase=phase,
                  matched_pairs=pairs, boot_id=row[1], uptime=int(row[2]), config_sha256=row[4],
                  identity_sha256=ident[:64], key=hashlib.sha256(key.encode()).hexdigest())
    if pairs is None:
        record["evidence"] = "receipt"
    return record, key, tls[:64], lines[8], lines[3]


def _pin(ctx, key):
    hosts = ctx.run / "hosts"
    line = f"{dr.HOST} ssh-ed25519 {key}\n"
    if not os.path.lexists(hosts):
        require(ctx.old_hosts.resolve() != hosts.resolve() and
                hashlib.sha256(key.encode()).hexdigest() != dr.trust(ctx.old_hosts), "old trust")
        with hosts.open("x") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(line)
    require(not hosts.is_symlink() and hosts.is_file() and hosts.stat().st_nlink == 1 and
            hosts.read_text() == line and dr.trust(hosts) != dr.trust(ctx.old_hosts),
            "changed or reused host key")


def _ssh(ctx, host, dev, command, *, reject=False, timeout=30):
    args = soak.ssh_command(host, ctx.run / "hosts", dev, model=True)
    args[1:1] = ["-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "HostKeyAlias=" + dr.HOST]
    args[-1] = command
    with _prompt(ctx, _secret(reject=reject)):
        proc = subprocess.run(args, capture_output=True, timeout=timeout)
    if reject:
        require(proc.returncode == 255 and
                re.search(rb"Permission denied \((?:[\w-]+,)*password(?:,[\w-]+)*\)\.\s*\Z",
                          proc.stderr),
                "missing explicit SSH rejection")
    else:
        require(proc.returncode == 0, "SSH failed or outcome uncertain")
    return proc


def _luci(host, dev, pin, reject):
    # Authenticate the self-signed certificate against the USB observation before sending HTTP.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE

    class BoundHTTPS(http.client.HTTPSConnection):
        def connect(self):
            with socket.socket() as sock:
                sock.settimeout(10)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dev.encode() + bytes(1))
                sock.connect((host, 443))
                self.sock = context.wrap_socket(sock, server_hostname=host)
            cert = self.sock.getpeercert(binary_form=True)
            require(pin in (hashlib.sha256(cert).hexdigest(),
                            hashlib.sha256(ssl.DER_cert_to_PEM_cert(cert).encode()).hexdigest()),
                    "LuCI certificate changed")

    client = BoundHTTPS(host, timeout=10, context=context)
    try:
        body = urllib.parse.urlencode(dict(luci_username="root",
                                          luci_password=_secret(reject=reject)))
        client.request("POST", "/cgi-bin/luci/", body, {"Content-Type": "application/x-www-form-urlencoded"})
        response = client.getresponse()
        response.read()
        cookies = [v.split(";")[0] for k, v in response.getheaders()
                   if k.lower() == "set-cookie" and v.startswith("sysauth")]
        if reject:
            require(response.status == 403 and not cookies and
                    response.getheader("X-LuCI-Login-Required") == "yes", "LuCI rejection missing")
            return
        require(response.status in (200, 302, 303) and
                any(re.fullmatch(r"sysauth(?:_https)?=[^\s;]+", c) for c in cookies),
                "LuCI login failed")
        client.request("GET", "/cgi-bin/luci/admin/status/overview", headers={"Cookie": "; ".join(cookies)})
        response = client.getresponse()
        page = response.read()
        require(response.status == 200 and b"luci-static" in page and b"luci_password" not in page,
                "authenticated overview missing")
    finally:
        client.close()


def _guard(record, status):
    return ("set -eu\n[ \"$(cat /proc/sys/kernel/random/boot_id)\" = " + record["boot_id"] +
            " ]\n[ \"$(" + MANAGER + " status)\" = " + shlex.quote(status) + " ]\n")


def _login_guard(record):
    release = f"{record['serial']}\n{record['batch']}\n{record['active']}\n"
    return f"""set -eu
test "$(id -u)" = 0
test "$(cat /proc/sys/kernel/random/boot_id)" = {record['boot_id']}
test "$(cat /tmp/rg500l-resident-state)" = confirmed
printf %s {shlex.quote(release)} | cmp -s - /rom/etc/rg500l/release
set -- $({CONTROLS})
test "$#" = 4
test "${{#1}}" = 64
case "$1" in 00414230ffffffff{record['control']}*) ;; *) exit 1;; esac
test "$1" = "$2"
test "$1" = "$3"
test "$1" = "$4"
"""


def _transfer(ctx, adb):
    with tempfile.TemporaryDirectory(dir=ctx.run) as folder:
        sent, got = Path(folder)/"sent", Path(folder)/"got"
        data = os.urandom(12288)
        sent.write_bytes(data)
        remote = "/tmp/rg-accept-" + os.urandom(16).hex()
        try:
            _run([*adb, "push", str(sent), remote])
            _run([*adb, "pull", remote, str(got)])
            require(got.read_bytes() == data, "ADB transfer mismatch")
        finally:
            _run([*adb, "shell", "rm -f " + remote])


def _same(before, after, *, reboot):
    fields = ["serial", "batch", "key", "identity_sha256", "config_sha256"]
    if not reboot:
        fields += ["active", "control", "phase", "matched_pairs"]
    require(all(before[k] == after[k] for k in fields) and
            (before["boot_id"] != after["boot_id"]) == reboot, "boot or identity mismatch")


def _stress(ctx, adb, record, pid):
    marker = ctx.run / ("adbd-" + record["active"])
    # The full status was sampled just before this operation. Exclude
    # concurrent writers while checking the boot and terminating this PID.
    command = ("set -eu\nexec 9</tmp/rg500l-slot.lock\nflock -s -n 9\n"
               + _login_guard(record) + PID + f'\n[ "$pid" = {pid} ]\nkill "$pid"')
    with marker.open("x") as out:
        out.write(record["boot_id"])
        out.flush()
        os.fsync(out.fileno())
    ctx.event("adbd-restart-" + record["active"], active=record["active"], boot_id=record["boot_id"])
    # The daemon being terminated carries the shell. A disconnect alone proves nothing.
    subprocess.run([*adb, "shell", command], capture_output=True, timeout=15)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            dev, current = _connect(ctx)
            if current != adb:
                return dev, current
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)
    raise RuntimeError("no fresh ADB enumeration with ECM")


def _public(ctx, dev, record):
    def run(command, *, timeout=30):
        result = _ssh(ctx, dr.HOST, dev, "set -eu\n[ \"$(cat /proc/sys/kernel/random/boot_id)\" = "
                      + record["boot_id"] + " ]\n" + command, timeout=timeout)
        result.stdout = result.stdout.decode()
        return result

    def link():
        sample = residentcell._read(run, (*residentcell.STATUS, 4, 6))
        device, rx, tx, radio = residentcell._link(sample)
        # A static default and an IPv6 RA can share the same cellular link.
        require(not residentcell._pending(sample) and radio.startswith("5G") and
                all(sample[f] and all(residentcell._unique([route], device) for route in sample[f])
                    for f in (4, 6)),
                "missing dual-stack 5G WAN")
        return device, rx, tx

    device, rx, tx = link()
    for family in (4, 6):
        page = run(f"uclient-fetch -{family} --no-proxy -T 15 -O - https://example.com/")
        require("Example Domain" in page.stdout and b"Redirected to " not in page.stderr,
                "public HTTPS failed")
        new, received, sent = link()
        require(device == new and received > rx and sent > tx, "missing cellular traffic")
        rx, tx = received, sent


def _sample(ctx, slot, adb):
    return _parse(ctx, slot, _run([*adb, "shell", PROBE], timeout=180))


@_checked
def wait_ready(ctx, slot, phase, timeout):
    """Poll only read-only ADB evidence. No login, restart, or public request."""
    require(slot in ("a", "b") and phase in ("await-return", "complete") and
            (slot == "a" or phase == "complete") and 0 < timeout <= 240,
            "invalid readiness window")
    deadline = time.monotonic() + timeout
    token = _DEADLINE.set(deadline)
    try:
        while time.monotonic() < deadline:
            try:
                dev, adb = _connect(ctx)
                raw = _run([*adb, "shell", READY], timeout=5)
                state, serial, batch, active, boot_id, uptime = raw.splitlines()
                manifest = ctx.release[0]
                if (state == "confirmed" and active == slot and serial == str(manifest["serial"])
                        and batch == manifest["batch"] and re.fullmatch("[0-9a-f]{32}", batch)
                        and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot_id)
                        and re.fullmatch(r"[0-9]+\.[0-9]+", uptime)
                        and _connect(ctx) == (dev, adb) and time.monotonic() <= deadline):
                    return dict(active=active, serial=int(serial), batch=batch, boot_id=boot_id,
                                uptime=int(uptime.split(".")[0]))
            except (RuntimeError, OSError, ValueError, KeyError, TypeError, IndexError,
                    subprocess.SubprocessError):
                # ECM, ADB and confirmation may become ready independently.
                pass
            time.sleep(min(2, max(0, deadline - time.monotonic())))
        raise RuntimeError("confirmed management boot not observed before deadline")
    finally:
        _DEADLINE.reset(token)


@_checked
def accept(ctx, slot, *, previous=None, stress=False):
    _secret()
    dev, adb = _connect(ctx)
    record, key, tls, pid, _ = _sample(ctx, slot, adb)
    if previous is not None:
        _same(previous, record, reboot=True)
    _pin(ctx, key)
    _transfer(ctx, adb)
    if stress and not (ctx.run / ("adbd-" + slot + ".passed")).exists():
        dev, adb = _stress(ctx, adb, record, pid)
        current, new_key, new_tls, new_pid, _ = _sample(ctx, slot, adb)
        _same(record, current, reboot=False)
        require((key, tls) == (new_key, new_tls) and new_pid != pid, "adbd restart unproven")
        _transfer(ctx, adb)
        with (ctx.run / ("adbd-" + slot + ".passed")).open("x") as out:
            out.write(record["boot_id"])
    for host, interface in ((dr.HOST, dev), (LAN, _lan(dev))):
        for reject in (False, True):
            _ssh(ctx, host, interface, _login_guard(record), reject=reject)
            _luci(host, interface, tls, reject)
    _public(ctx, dev, record)
    require(_connect(ctx) == (dev, adb), "USB transport changed")
    final, final_key, final_tls, _, _ = _sample(ctx, slot, adb)
    require((key, tls) == (final_key, final_tls), "management identity changed")
    _same(record, final, reboot=False)
    return dict(final, public_https=True)


def _action(record, action):
    if action == "reboot":
        require(record["serial"] == 8 and
                (record["active"], record["phase"], record["control"]) in (
                    ("a", "await-return", "0f0001000e000100"),
                    ("b", "complete", "0e0001000f000100")),
                "unexpected normal reboot state")
        return "ubus call system reboot"
    require(record["uptime"] > 300 and record["phase"] == "await-return" and
            record["active"] == "a", "not ready for bootstrap action")
    if action == "download" and record["control"] == "0f0101000e000100":
        return MANAGER + " check-download\nubus call system reboot_download"
    if action == "finish-bootstrap" and record["control"] == "0f0201000e000100":
        return MANAGER + " finish-bootstrap " + record["batch"] + " " + record["boot_id"]
    raise RuntimeError("unexpected bootstrap control")


def _submit_mirror(command):
    # The manager reboots directly on success, so it cannot return an SSH
    # exit status. Only acknowledge dispatch. The new B must prove completion.
    return f"""test -x {MANAGER}
(trap '' HUP; exec {command}) </dev/null >/dev/console 2>&1 &
child=$!
kill -0 "$child"
printf 'rg-ab submitted %s\\n' "$child"
"""


@_checked
def request(ctx, expected, action):
    require(action in ("reboot", "download", "finish-bootstrap") and
            expected["public_https"] is True, "invalid field request")
    _secret()
    dev, adb = _connect(ctx)
    current, key, _, _, status = _sample(ctx, expected["active"], adb)
    _same(expected, current, reboot=False)
    require(expected["uptime"] > 300 or action == "reboot", "premature acceptance")
    require(current["uptime"] >= expected["uptime"] and (ctx.run / "hosts").is_file(),
            "stale acceptance")
    _pin(ctx, key)
    operation = _action(current, action)
    mirror = action == "finish-bootstrap"
    command = _guard(current, status) + (_submit_mirror(operation) if mirror else operation)
    ctx.event(f"request-{action}-{current['active']}", action=action, boot_id=current["boot_id"])
    try:
        reply = _ssh(ctx, dr.HOST, dev, command, timeout=180)
        if mirror:
            require(re.fullmatch(rb"rg-ab submitted [1-9][0-9]*\n", reply.stdout),
                    "missing mirror dispatch")
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError("SSH request unacknowledged; outcome unknown, do not resend") from None
    return "acknowledged"
