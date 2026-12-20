"""Bounded old-A visit and old-B installation of the initial signed A."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import struct
import tempfile
import time

from kernel import trial
from kernel.mtk import require
from . import (abbuild, abhealth, abseed, abupdate, abvisit, downloadreturn, fullimage,
               dual, install, mtdpolicy, resident, returnb, soak, ubi, upgrade)

PREFIX = "/tmp/rg-abbridge."
FILES = {29: "rootfs.ubi", 28: "root_ro.sig", 27: "boot.img"}
FAILED = "0e0600000f010100"
ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SHA = r"[0-9a-f]{64}"
sha = fullimage.sha


def _inputs(ctx):
    require(ctx.port == "1-1.4" and re.fullmatch(SHA, ctx.pin), "invalid field binding")
    trial.check_host()
    require(abhealth.references(ctx.package, ctx.accepted, ctx.backup) == ctx.refs,
            "changed recovery chain")
    abupdate.Bundle("b", upgrade.read(ctx.old_b / "root.squashfs", ubi.ROOT_LIMIT),
                    upgrade.read(ctx.old_b / "root_ro.sig", 3680),
                    upgrade.read(ctx.old_b / upgrade.BOOT, 32 << 20)).validate()
    require(abseed.verify_bootstrap(ctx.run, ctx.release, ctx.public, ctx.pin,
                                    ctx.backup, ctx.refs) == ctx.extras, "changed bootstrap")


def _control(raw):
    value = trial.decode_control(raw)
    require(all(raw[p:p+32] == raw[2048:2080] for p in range(2048, len(raw), ubi.PEB)),
            "conflicting control copies")
    return value


def _changed(raw, value):
    _control(raw)
    result = bytearray(raw)
    for p in range(2056, len(raw), ubi.PEB):
        result[p:p+8] = bytes.fromhex(value)
    return bytes(result)


def _id(read):
    value = read(trial.BOOT_ID).decode("ascii")
    require(re.fullmatch(ID + "\n", value), "invalid boot identity")
    return value[:-1]


def _inspect_a(ctx, read):
    mtdpolicy.compare(dual.policy(), resident.parse_policy(read(resident.PROBE).decode()))
    returnb._mounts(read("cat /proc/self/mountinfo").decode())
    read(returnb._STORAGE + returnb._TMP + returnb._ABSENT + returnb._ECC)
    require(read("cat /proc/device-tree/chosen/rg500l,kernel-sha256") ==
            abhealth.KERNEL.encode() + b"\0" and
            read("cat /tmp/rg500l-resident-state") == b"confirmed\n", "not confirmed A")
    require(read("sha256sum /dev/mtd49ro").split() ==
            [ctx.refs[0][49].encode(), b"/dev/mtd49ro"], "unexpected partition table")


def _directory(ctx, name):
    path = mtdpolicy.private_dir(ctx.run) / name
    require(not os.path.lexists(path), "entry already attempted")
    path.mkdir(mode=0o700)
    return path


def _save(folder, name, data):
    with (folder / name).open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _record(ctx, folder, result):
    _save(folder, "receipt.json", abseed._json(result))
    ctx.event(folder.name + "-complete", **result)
    return result


def _ssh_a(ctx, iface):
    trust = downloadreturn.trust(ctx.old_hosts)
    cmd = soak.ssh_command(downloadreturn.HOST, ctx.old_hosts, iface, model=True)[:-1]
    require(downloadreturn.usb_port(iface) == ctx.port, "wrong old USB route")
    askpass = os.environ.get("SSH_ASKPASS")
    require(askpass and os.path.isabs(askpass) and os.access(askpass, os.X_OK),
            "missing authorized old SSH identity")
    env = {k: v for k, v in os.environ.items() if not k.startswith("RG_")}
    env["SSH_ASKPASS_REQUIRE"] = "force"
    cmd[1:1] = ["-oHostKeyAlgorithms=ssh-ed25519"]
    return trust, cmd, env


def reboot_a(ctx, iface, initial):
    """One normal reboot with the host USB monitor armed, before the DA starts."""
    boot, digest = initial["boot_id"], initial["misc_sha256"]
    require(initial["active"] == "a" and not initial["writes"] and re.fullmatch(ID, boot)
            and re.fullmatch(SHA, digest) and re.fullmatch("0f0[012]01000e000100", initial["control"]),
            "not a verified old A")
    _, cmd, env = _ssh_a(ctx, iface)
    script = f"""set -eu
test "$({trial.BOOT_ID})" = {boot}
test "$(cat /tmp/rg500l-resident-state)" = confirmed
test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29
test "$(sha256sum /dev/mtd3ro)" = "{digest}  /dev/mtd3ro"
exec ubus call system reboot"""
    ctx.event("legacy-reboot", boot_id=boot, control=initial["control"])
    result = subprocess.run([*cmd, script], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=20)
    require(result.returncode == 0, "legacy reboot unacknowledged, do not resend")


def authorized_a(ctx, iface, *, exchange=False, before_exchange=None):
    _inputs(ctx)
    require(not exchange or callable(before_exchange), "missing before_exchange callback")
    trust, cmd, env = _ssh_a(ctx, iface)
    cmd[cmd.index("-nT")] = "-T"
    with tempfile.TemporaryDirectory(dir=ctx.run, prefix="old-ssh-") as tmp:
        socket = os.path.relpath(Path(tmp) / "s")
        require(len(os.fsencode(socket)) < 100, "SSH control path too long")
        base = [*cmd[:-1], "-S", socket]
        host = cmd[-1]
        login = subprocess.run([*base, "-MNf", host], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               env=env, timeout=15)
        require(login.returncode == 0, "old A SSH authorization failed")
        try:
            return _authorized(ctx, iface, exchange, trust,
                               [*base, "-oBatchMode=yes", host], env, before_exchange)
        finally:
            subprocess.run([*base, "-O", "exit", host], env=env, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait_health(read, boot, raw):
    uptime = read("cut -d. -f1 /proc/uptime").strip()
    require(uptime.isdigit(), "invalid old A uptime")
    delay = max(0, 310 - int(uptime))
    deadline = time.monotonic() + delay + 90
    time.sleep(delay)
    # The marker precedes the four commits. Only sample after the writer unlocks.
    probe = """mark=/tmp/rg500l-abhealth-started
test ! -L "$mark"
if test -f "$mark"; then
    exec 9</tmp/rg500l-slot.lock
    if flock -n 9; then cat /dev/mtd3ro; fi
fi"""
    while time.monotonic() < deadline:
        observed = read(probe)
        require(_id(read) == boot, "old A rebooted during health check")
        if observed:
            require(observed == _changed(raw, abvisit.A), "unexpected old A health change")
            if time.monotonic() < deadline:
                return observed
            break
        time.sleep(2)
    raise ValueError("old A health reset timed out")


def _unit(ctx, read):
    info = read("if test -e /sys/bus/nvmem/devices/mtk-devinfo0/nvmem; then "
                "printf N; cat /sys/bus/nvmem/devices/mtk-devinfo0/nvmem; "
                "else printf D; cat /proc/device-tree/chosen/atag,devinfo; fi")
    require((info[:1] == b"N" and len(info) == 801) or
            (info[:1] == b"D" and len(info) == 805 and struct.unpack_from("<I", info, 1)[0] == 200),
            "invalid device identity")
    offset = 1 if info[:1] == b"N" else 5
    chip = ("%08x%08x%08x%08x" % struct.unpack_from("<4I", info, offset + 48)).encode()
    require(sha(chip) == abbuild._unit(ctx.backup), "wrong device")


def _authorized(ctx, iface, exchange, trust, cmd, env, before_exchange):

    def read(script, data=b""):
        require(downloadreturn.usb_port(iface) == ctx.port and
                downloadreturn.trust(ctx.old_hosts) == trust, "old USB binding changed")
        proc = subprocess.run([*cmd, "set -e\n" + script], input=data, capture_output=True,
                              timeout=185, env=env)
        require(proc.returncode == 0, "old A SSH authorization or command failed")
        return proc.stdout

    boot = _id(read)
    raw = read("cat /dev/mtd3ro")
    ctrl = _control(raw)
    if re.fullmatch("0f0[3456]01000e000100", ctrl):
        raw = _wait_health(read, boot, raw)
        ctrl = _control(raw)
    require(re.fullmatch("0f0[012]01000e000100", ctrl), "old A is not exchangeable")
    expected = _changed(raw, abvisit.B[0])
    _inspect_a(ctx, read)
    _unit(ctx, read)
    read('test "$(id -u)" = 0\ntest "$(cut -d. -f1 /proc/uptime)" -gt 300\n'
         'test -f /tmp/rg500l/management-ready\n'
         'test "$(cat /rom/etc/rg500l/model)" = "$(printf \'cellular\\ngeneric\\n6\')"')
    require(_id(read) == boot and read("cat /dev/mtd3ro") == raw, "old A changed")
    result = dict(active="a", boot_id=boot, control=ctrl, writes=[], misc_sha256=sha(raw))
    if not exchange:
        return result
    require(before_exchange(dict(result, writes=[]), raw) is not False, "old A exchange rejected")
    folder = _directory(ctx, "entry-exchange")
    _save(folder, "before", raw)
    binary = ctx.extras["abbridge"]
    path = PREFIX + "exchange"
    read(f"umask 077\nset -C\ncat > {path}\nchmod 700 {path}", binary)
    for check in (True, False):
        trial.check_host()
        args = f"from-a {boot} {sha(raw)}" + (" --check" if check else "")
        out = read(f'test "$(sha256sum {path})" = "{sha(binary)}  {path}"\n{path} {args}')
        require(out == (b"RG-BRIDGE checked\n" if check else b"RG-BRIDGE complete\n"),
                "old A exchange failed")
    require(_id(read) == boot and read("cat /dev/mtd3ro") == expected, "wrong A exchange")
    result.update(control=abvisit.B[0], misc_sha256=sha(expected))
    _record(ctx, folder, result)
    read(f'test "$({trial.BOOT_ID})" = {boot}\nreboot')
    return result


def _transport(port):
    lines = subprocess.check_output(["adb", "devices", "-l"], timeout=10).decode().splitlines()
    rows = [line.split() for line in lines[1:] if line.strip()]
    require(port == "1-1.4" and len(rows) == 1 and rows[0][1:3] == ["device", "usb:"+port]
            and re.fullmatch(r"transport_id:[1-9][0-9]*", rows[0][-1]), "ambiguous old B USB")
    dev = Path("/sys/bus/usb/devices") / port
    require([(dev / key).read_text().strip() for key in ("product", "idVendor", "idProduct")]
            == ["RG500L-EU", "2c7c", "7003"], "not old B USB")
    return rows[0][-1].split(":")[1]


def _reader(ctx):
    transport = _transport(ctx.port)

    def read(script):
        trial.check_host()
        require(_transport(ctx.port) == transport, "old B transport changed")
        command = "sh -ec " + shlex.quote(script) + " && printf RG_DONE"
        # Old B advertises a 4096-byte ADB packet, including service and NUL.
        require(len(command.encode()) + len(b"exec:\0") <= 4096, "old B ADB request too long")
        raw = subprocess.check_output(["adb", "-t", transport, "exec-out", command], timeout=185)
        if not raw.endswith(b"RG_DONE"):
            stop = re.search(rb"RG-BRIDGE stopped at line (\d+); do not retry", raw)
            if stop:
                raise ValueError("old B bridge stopped at line " + stop[1].decode())
            raise ValueError("old B command failed")
        return raw[:-7]
    return read


def _returned(ctx, returned, boot, now):
    require(isinstance(returned, dict), "missing rollback evidence")
    path = mtdpolicy.private_dir(ctx.run / "entry-rollback")
    saved = json.loads(upgrade.read(path / "receipt.json", 4096))
    trial_id = returned.get("trial_boot_id")
    require(returned == dict(saved, trial_boot_id=trial_id) and
            isinstance(trial_id, str) and re.fullmatch(ID, trial_id) and
            len({saved["boot_id"], trial_id, boot}) == 3 and saved["pin"] == ctx.pin and
            saved["control"] == trial.TRY_A and saved["writes"] == [29, 28, 27] and
            saved["phase"] == "rollback" and saved["active"] == "b" and
            saved["boot_sha256"] == install.padded_digest(ctx.extras["rollback.img"], 32 << 20)
            and now - saved["started"] >= 300, "unproven rollback")
    return trial_id


def _inspect(ctx, read, returned, isolated_boot):
    boot = _id(read)
    raw = read("cat /dev/mtd3ro")
    ctrl = _control(raw)
    if isolated_boot is not None:
        require(returned is None and boot == isolated_boot and ctrl == FAILED and
                not os.path.lexists(ctx.run / "entry-rollback") and
                not os.path.lexists(ctx.run / "entry-bootstrap"), "invalid isolated B entry")
    else:
        require(ctrl in (abvisit.B if returned is None else (FAILED,)), "unexpected old B control")
    if returned is not None:
        _returned(ctx, returned, boot, time.monotonic())
    install.guard(boot.encode(), ctrl)
    _unit(ctx, read)
    flags = read("cat /proc/cmdline").split()
    require(sorted(f for f in flags if f.startswith((b"bootslot=", b"ubi."))) ==
            [b"bootslot=b", b"ubi.mtd=42"], "not running B")
    read('test "$(cat /sys/class/ubi/ubi0_0/name)" = rootfs\n'
         'grep -q r39359-16caa1fe55 /etc/openwrt_release\n'
         'grep -q " /overlay ubifs rw," /proc/mounts')
    read('test "$(id -u)" = 0\ntest "$(uname -r)" = 5.15.150\n'
         'test -f /tmp/rg500l-boot-complete\ntest ! -L /tmp/rg500l-boot-complete\n'
         'test "$(cat /sys/class/ubi/ubi0_0/reserved_ebs)" = 123\n'
         'test "$(cat /sys/class/ubi/ubi0_1/reserved_ebs)" = 889\n'
         'ubus call system board >/dev/null\n'
         'for f in /tmp/rg-abbridge.* /tmp/rg500l-upgrade /tmp/sysupgrade /tmp/rg500l-*-started; '
         'do test ! -e "$f"; test ! -L "$f"; done')
    install.guard(boot.encode(), ctrl)
    require(_id(read) == boot and read("cat /dev/mtd3ro") == raw, "old B changed")
    return dict(active="b", boot_id=boot, control=ctrl, writes=[],
                misc_sha256=sha(raw)), raw


def inspect_b(ctx, *, returned=None, isolated_boot=None):
    _inputs(ctx)
    return _inspect(ctx, _reader(ctx), returned, isolated_boot)[0]


def _upload(ctx, read, boot, local, name, digest, mode=600):
    target = PREFIX + name
    tmp = read("mktemp /tmp/rg-upload.XXXXXXXX").decode().strip()
    require(re.fullmatch(r"/tmp/rg-upload\.[a-zA-Z0-9]{8}", tmp), "unsafe RAM upload")
    transport = _transport(ctx.port)
    require(_id(read) == boot, "changed upload destination")
    subprocess.run(["adb", "-t", transport, "push", local, tmp], check=True,
                   capture_output=True, timeout=185)
    read(f'test "$({trial.BOOT_ID})" = {boot}\ntest ! -L {tmp}\n'
         f'test "$(sha256sum {tmp})" = "{digest}  {tmp}"\nchmod {mode} {tmp}\n'
         f'test ! -e {target}\ntest ! -L {target}\nln {tmp} {target}\nrm {tmp}')


def _bridge(read, boot, digest, helper, action, check=False):
    path = PREFIX + "helper"
    out = read(f'test "$(sha256sum {path})" = "{helper}  {path}"\n'
               f'{path} {action} {boot} {digest}' + (" --check" if check else ""))
    require(out == (b"RG-BRIDGE checked\n" if check else b"RG-BRIDGE complete\n"),
            "bridge rejected " + action)


def _program(read, boot, isolated, line, uploads, order):
    require(order in ((29, 28, 27), (29, 27)) and tuple(uploads) == order,
            "unsafe A write plan")
    commands = ['test ! -L /tmp/rg500l-slot.lock', 'exec 9</tmp/rg500l-slot.lock',
                'flock -n 9']
    for i in order:
        path = PREFIX + FILES[i]
        dev = f"/dev/mtd{i}"
        commands.extend([
            f'test "$({trial.BOOT_ID})" = {boot}',
            f'test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 42',
            f'test "$(sha256sum /dev/mtd3ro)" = "{sha(isolated)}  /dev/mtd3ro"',
            f'test "$(sha256sum {PREFIX}isolated)" = "{sha(line)}  {PREFIX}isolated"',
            f'test ! -L {path}', f'test -f {path}',
            f'test "$(sha256sum {path})" = "{uploads[i]}  {path}"',
            f'test -c {dev}', f'test ! -L {dev}',
            f'test "$(cat /sys/class/mtd/mtd{i}/ecc_failures)" = 0',
            f'test "$(cat /sys/class/mtd/mtd{i}/corrected_bits)" = 0',
            'for m in /sys/class/ubi/ubi*/mtd_num; do id=$(cat "$m"); '
            'case "$id" in 27|28|29) exit 1;; esac; done',
            f'flash_erase -q {dev} 0 0', f'nandwrite -q -p -k {dev} {path}', 'sync',
            f'echo synced-{i}'])
    require(read("\n".join(commands)) == b"".join(f"synced-{i}\n".encode() for i in order),
            "incomplete A write receipt")


def stage_a(ctx, *, returned=None, isolated_boot=None):
    _inputs(ctx)
    read = _reader(ctx)
    result, raw = _inspect(ctx, read, returned, isolated_boot)
    boot = result["boot_id"]
    first = returned is None
    phase = "rollback" if first else "bootstrap"
    order = (29, 28, 27) if first else (29, 27)
    read('test "$(cut -d. -f1 /proc/uptime)" -gt 300\n'
         'for tool in flock flash_erase nandwrite sync; do command -v "$tool" >/dev/null; done')
    folder = _directory(ctx, "entry-" + phase)
    _save(folder, "before", raw)
    bundle = ctx.release[1][0].bundle
    image = ctx.extras["rollback.img"] if first else bundle.boot
    boot_pin = install.padded_digest(image, 32 << 20)
    sig_pin = install.padded_digest(bundle.signature, 1 << 20)
    media = folder / FILES[29]
    digest = abseed.make(ctx.run, ctx.release, "a", "rollback-test" if first else phase,
                         boot, media)
    size = media.stat().st_size
    require(0 < size <= ubi.ROOT_LIMIT and size % ubi.PEB == 0 and
            re.fullmatch(SHA, digest) and len(bundle.signature) == 3680,
            "wrong reset payload")
    uploads = {29: digest}
    if first:
        uploads[28] = sha(bundle.signature)
        _save(folder, FILES[28], bundle.signature)
    uploads[27] = sha(image)
    _save(folder, FILES[27], image)
    helper = ctx.extras["abbridge"]
    free = read("df -k /tmp | tail -n 1 | awk '{print $4}'").strip()
    require(free.isdigit() and int(free)*1024 > size + len(image) + len(helper) + (16 << 20),
            "not enough staging RAM")

    def publish(name, data, mode=600):
        _save(folder, name, data)
        _upload(ctx, read, boot, folder / name, name, sha(data), mode)

    publish("helper", helper, 700)
    for i in order:
        _upload(ctx, read, boot, folder / FILES[i], FILES[i], uploads[i])
    before = sha(raw)
    if isolated_boot is not None:
        publish("retry", f"{boot} {ctx.pin} {before} rollback\n".encode())
    elif not first:
        publish("returned", (f'{returned["boot_id"]} {returned["trial_boot_id"]} {boot} '
                             f'{ctx.pin} {returned["boot_sha256"]} {before} timeout-300\n').encode())
    isolated = _changed(raw, "0e060000" + result["control"][8:])
    after = sha(isolated)
    line = f"{boot} {ctx.pin} {phase} {before} {after}\n".encode()
    _bridge(read, boot, before, sha(helper), "isolate-a", True)
    _bridge(read, boot, before, sha(helper), "isolate-a")
    require(read("cat " + PREFIX + "isolated") == line and read("cat /dev/mtd3ro") == isolated,
            "invalid isolation receipt")
    _save(folder, "isolated", line)
    install.guard(boot.encode(), _control(isolated))
    ctx.event(folder.name + "-writing", phase=phase, boot_id=boot, targets=list(order))
    _program(read, boot, isolated, line, uploads, order)
    install.guard(boot.encode(), _control(isolated))
    targets = ",".join(map(str, order))
    publish("written", (f"{digest} {sha(line)} {boot} {ctx.pin} {phase} {targets} "
                        f"{sig_pin} {boot_pin} synced\n").encode())
    _bridge(read, boot, after, sha(helper), "try-a", True)
    _bridge(read, boot, after, sha(helper), "try-a")
    pending = _changed(isolated, trial.TRY_A)
    require(_id(read) == boot and read("cat /dev/mtd3ro") == pending, "wrong trial selection")
    result.update(control=trial.TRY_A, writes=list(order), pin=ctx.pin, phase=phase,
                  misc_sha256=sha(pending), boot_sha256=boot_pin, media_sha256=digest,
                  template_sha256=sha(bundle.media), started=time.monotonic())
    _record(ctx, folder, result)
    read(f'test "$({trial.BOOT_ID})" = {boot}\nreboot')
    return result
