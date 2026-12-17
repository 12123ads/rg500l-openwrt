"""One isolated AB256 DA read session. No user-supplied commands or addresses."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time

from kernel import trial
from kernel.mtk import require
from . import TOP, downloadtrace, upgrade
from .full import spflash
from .fullimage import load_layout

APP = "SP_Flash_Tool_v6.2124_Linux"
FACTORY = TOP / "private/input/RG500L-EU_OpenWrt_23.05.3_AB256"
FILES = {
    "SPFlashToolV6": "0da1472e3c1cd4f02d2a6b9f1209f19b0a0c69c9d70ca4a6c6a720a3ca7ee8a5",
    "console_mode.xsd": "df5e40f0d8658b867f861a766804132ba3cb9f2eb34830e9ad4987bdf7e383d5",
    "libflash.1.0.0.so": "dce56acf3272b0ac0f0ed4ae4960dbd1700b36e32bee3fc02c47cbd635581b46",
    "libimagechecker.1.0.0.so": "d434db0c03aadb745647ff30c34aff58b0039f6edc5554dbef51cc0d72b41b67",
    "libsla_challenge.so": "ebc6768e9f1c359e911449c2e3b19f96de8968c74958798b2f08d136f4445722",
    "option.ini": "d515e0c5be4973f399e808a523123d920ec15ceef538257be32a44e232cd8bc3",
}
COMPAT = {
    "acm_compat.c": "622ac8a179bdd394a5a8086e5df6d524aae35e4686bcc162875a840ceba7a81c",
    "acm_compat.so": "4ca9b506671de4246aa6e1cc03277c585b0d97a4a6057d275719f09d85347db5",
}
XML = b"""<?xml version="1.0" encoding="utf-8"?>
<cflashtool-config version="1.0">
<general>
<connect-args baud_rate="115200" conn_stage="2nd DA" version="1.0" timeout_ms="180000" com_port_name="" com_port_type="USB-PCIE">
<flash-xml>/package/download_agent/flash.xml</flash-xml><auth-file/><cert-file/>
</connect-args>
<runtime-parameter log_channel="UART" version="1.0" da_log_level="INFO" battery_status="0" system_os="LINUX" checksum_level="1"/>
<log-info version="1.0" clean_hours="720" log_path="/work/logs"/>
</general>
<commands>
<READ-PARTITION version="1.0" partition="pmt"><target-file file_name="/work/pmt.bin" file_type="LOCAL_FILE" version="1.0"/></READ-PARTITION>
<READ-PARTITION version="1.0" partition="misc"><target-file file_name="/work/misc.bin" file_type="LOCAL_FILE" version="1.0"/></READ-PARTITION>
<REBOOT version="1.0" action="IMMEDIATE"/>
</commands>
</cflashtool-config>
"""


def _private(path, directory=False):
    info = path.lstat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o7077 and
            (stat.S_ISDIR(info.st_mode) if directory else
             stat.S_ISREG(info.st_mode) and info.st_nlink == 1), "unsafe vendor input")
    return info


@contextmanager
def _lock(ctx):
    home = upgrade.directory(ctx.spft)
    _private(home, True)
    path = home / "rg500l-spft.lock"
    info = _private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as lock:
        require(os.path.samestat(info, os.fstat(lock.fileno())), "changed vendor lock")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("vendor tool busy") from None
        yield


def _inputs(ctx):
    require(ctx.port == "1-1.4", "unsupported physical port")
    app = ctx.spft / APP
    _private(app, True)
    require({p.name for p in app.iterdir()} == FILES.keys(), "unexpected vendor files")
    for base, pins in ((app, FILES), (ctx.spft, COMPAT)):
        for name, digest in pins.items():
            path = base / name
            _private(path)
            with upgrade.regular(path, 128 << 20) as src:
                require(hashlib.file_digest(src, "sha256").hexdigest() == digest,
                        "untrusted vendor component")
    require(os.access(app / "SPFlashToolV6", os.X_OK), "vendor tool not executable")
    factory = FACTORY.resolve(strict=True)
    for folder in (factory, factory / "download_agent"):
        _private(folder, True)
    for name in (spflash.SCATTER, *("download_agent/" + n for n in spflash.AGENTS)):
        _private(factory / name)
    spflash.verify_factory(factory, load_layout())
    _check_processes()
    return factory


def _check_processes():
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = comm.read_bytes().rstrip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        require(not name.startswith((b"SPFlashTool", b"flash_tool", b"qemu-system", b"fastboot")),
                "conflicting flash tool or simulator")


def verify_tools(ctx):
    with _lock(ctx):
        _inputs(ctx)


def prepare(ctx, directory):
    verify_tools(ctx)
    _private(upgrade.directory(ctx.run), True)
    require(directory.is_absolute() and directory.is_relative_to(ctx.run) and
            directory.name not in ("", ".."), "unsafe session path")
    _private(upgrade.directory(directory.parent), True)
    directory.mkdir(mode=0o700)
    (directory / "logs").mkdir(mode=0o700)
    task = directory / "read.xml"
    with os.fdopen(os.open(task, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as out:
        out.write(XML)
    check = subprocess.run(["/usr/bin/xmllint", "--nonet", "--noout", "--schema",
                            ctx.spft / APP / "console_mode.xsd", task],
                           env={}, capture_output=True, timeout=10)
    require(check.returncode == 0 and upgrade.read(task, len(XML)) == XML, "invalid read task")
    return task


def _receipt(directory, port):
    trace = downloadtrace.report(directory)
    require(trace["port"] == port and trace["operation"] == "read-pmt-misc" and
            trace["handshake"] in ("brom", "preloader-v3") and trace["da_reboot_ack"] is True,
            "unexpected DA transcript or missing reboot acknowledgement")
    pmt = upgrade.read(directory / "pmt.bin", 524288)
    require(len(pmt) == 524288 and hashlib.sha256(pmt).hexdigest() == trial.PMT, "wrong PMT")
    misc = upgrade.read(directory / "misc.bin", 1048576)
    record = misc[2048:2080]
    require(len(misc) == 1048576 and record[:8] == bytes.fromhex("00414230ffffffff") and
            all(misc[n:n+32] == record for n in range(2048, len(misc), 262144)),
            "invalid or divergent misc records")
    control = record[8:16]
    require(sorted(control[::4]) == [14, 15] and max(control[1::4]) <= 6 and
            max(control[2::4]) <= 1 and not any(control[3::4]), "invalid slot fields")
    return dict(trace, control=control.hex(), misc_sha256=hashlib.sha256(misc).hexdigest())


def _command(ctx, directory, factory):
    # SPFT binds the host's uevent socket using getpid(). A private PID
    # namespace gives every scanner port ID 2. Keep /proc empty instead.
    args = ["/usr/bin/sudo", "-n", "-u", f"#{os.getuid()}", "-g", "uucp", "--",
            "/usr/bin/bwrap", "--die-with-parent", "--unshare-ipc",
            "--unshare-uts", "--clearenv", "--dir", "/proc", "--tmpfs", "/tmp",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
            "--symlink", "usr/bin", "/bin", "--dev-bind", "/dev", "/dev",
            "--bind", directory, "/work", "--bind", directory / "logs", "/tmp/SP_FT_V6_Logs",
            "--chdir", "/work"]
    for path in ("/usr", "/etc", "/sys", "/run/udev"):
        args.extend(["--ro-bind", path, path])
    for src, dest in ((ctx.spft / APP, "/app"), (ctx.spft / "acm_compat.so", "/acm_compat.so"),
                      (directory / "read.xml", "/work/read.xml")):
        args.extend(["--ro-bind", src, dest])
    for name in (spflash.SCATTER, *("download_agent/" + n for n in spflash.AGENTS)):
        args.extend(["--ro-bind", factory / name, "/package/" + name])
    for key, value in dict(PATH="/usr/bin", HOME="/tmp", QT_QPA_PLATFORM="offscreen",
                           LANG="C.UTF-8", LD_LIBRARY_PATH="/app",
                           LD_PRELOAD="/acm_compat.so").items():
        args.extend(["--setenv", key, value])
    # Linux USB topology belongs in -p. The XML field only accepts COM-style names.
    return args + ["/usr/bin/stdbuf", "-oL", "-eL", "/app/SPFlashToolV6",
                   "-p", ctx.port, "-i", "/work/read.xml"]


def _initial(port, triggered):
    found = {}
    for vendor in Path("/sys/bus/usb/devices").glob("*/idVendor"):
        vid = vendor.read_text().strip()
        if vid in ("0e8d", "2c7c", "1d6b"):
            pid = vendor.with_name("idProduct").read_text().strip()
            if vid != "1d6b" or pid == "0104":
                found[vendor.parent.name] = vid + ":" + pid
    require(found == {port: "1d6b:0104"} or
            (not triggered and (not found or found == {port: "2c7c:7003"})),
            "ambiguous initial USB devices")
    return found.get(port)


def _event(packet, port, events, stamp):
    fields = dict(item.split(b"=", 1) for item in packet.split(b"\0") if b"=" in item)
    if fields.get(b"DEVTYPE") != b"usb_device" or fields.get(b"ACTION") not in (b"add", b"remove"):
        return
    path = fields[b"DEVPATH"].split(b"/")[-1].decode()
    vid, pid, _ = fields[b"PRODUCT"].split(b"/")
    usb = f"{int(vid, 16):04x}:{int(pid, 16):04x}"
    if path != port:
        require(not usb.startswith(("0e8d:", "2c7c:")) and usb != "1d6b:0104", "competing USB")
        return
    action = fields[b"ACTION"].decode()
    if action == "remove" and usb in ("0e8d:0003", "0e8d:2000"):
        return
    require(len(events) < 3, "extra USB transitions")
    events.append(dict(time=stamp, port=port, action=action, usb=usb))


def _scan(proc, console, monitor, port, events, trigger):
    import struct
    deadline = time.monotonic() + 180
    ready = False
    while True:
        require(time.monotonic() < deadline, "DA session timeout")
        try:
            data, ancillary, flags, sender = monitor.recvmsg(65536, 128)
        except BlockingIOError:
            pass
        else:
            require(sender[0] == 0 and not flags, "invalid USB event")
            # Some kernel uevents arrive without SCM_TIMESTAMPNS. Use the
            # host's receive time for those, never a time from the device.
            stamp = next((struct.unpack("ll", value)[0] for level, kind, value in ancillary
                          if level == socket.SOL_SOCKET and kind == 35), None)
            _event(data, port, events, int(time.time()) if stamp is None else stamp)
            continue
        if not ready:
            console.seek(0)
            log = console.read(8 << 20)
            if b"com port clue:" in log and log.endswith(b"\n"):
                clue = f"com port clue: COM://{port}.".encode()
                require(log.count(b"scan device START") == 1 and clue in log.splitlines()
                        and b"scan device succeed" not in log and b"failed" not in log
                        and (trigger is None or not events) and proc.poll() is None,
                        "unexpected scanner state")
                ready = True
                if trigger is not None:
                    trigger()
        code = proc.poll()
        if code is not None:
            require(ready and code == 0, "DA session failed")
            if trigger is None or len(events) == 3:
                return
        time.sleep(0.05)


def read_control(ctx, directory, trigger=None, *, reboot=None):
    task = prepare(ctx, directory)
    events = []
    with _lock(ctx), socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15) as monitor:
        factory = _inputs(ctx)
        monitor.setsockopt(socket.SOL_SOCKET, 35, 1)  # SO_TIMESTAMPNS, Linux x86_64
        monitor.bind((0, 1))
        monitor.setblocking(False)
        initial = _initial(ctx.port, trigger is not None)
        if reboot is not None:
            require(trigger is None and initial == "1d6b:0104", "wrong legacy reboot transport")
            reboot()
        if trigger is None and initial:
            # Never let a waiting vendor process intercept the reboot command.
            if reboot is None:
                print(f"Waiting for USB disconnect on {ctx.port}", file=sys.stderr, flush=True)
            subprocess.run(["/usr/bin/udevadm", "wait", "--removed", "--timeout=180",
                            "/sys/bus/usb/devices/" + ctx.port], check=True, timeout=181)
        require(upgrade.read(task, len(XML)) == XML, "changed read task")
        path = directory / "console.log"
        with path.open("xb") as out, path.open("rb") as console:
            proc = subprocess.Popen(_command(ctx, directory, factory), env={}, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT)
            try:
                _scan(proc, console, monitor, ctx.port, events, trigger)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                evidence = dict(events=events, intervention=trigger is None and reboot is None)
                with (directory / "usb-events.json").open("x") as stream:
                    json.dump(evidence, stream)
        result = _receipt(directory, ctx.port)
        transport = "0e8d:0003" if result["handshake"] == "brom" else "0e8d:2000"
        expected = [("add", transport)]
        if trigger is not None:
            expected = [("remove", "1d6b:0104"), *expected, ("add", "1d6b:0104")]
        elif initial:
            expected.insert(0, ("remove", initial))
        observed = [(event["action"], event["usb"]) for event in events]
        require(observed == expected, "USB events disagree with DA")
        return result
