"""Offline AB256 resident A or isolated, non-confirmable B trial. Never access or switch a device."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import sys
import tempfile

from . import HERE, abhealth, abupdate, dual, fullimage, image, root, ubi, ubiprobe, upgrade
from . import adb, identity, install as device, mtdpolicy
from .full import early, inputs, install
from kernel.mtk import require

SRC = HERE / "native"
PROCD = "a5284aa123737205ae55bf5ffd0aaa3e732077350d86156c225d8627e39f89b9"
MODEL = b"cellular\ngeneric\n7\n"
FORBIDDEN = (inputs.PROFILE, "sbin/rgfull", "etc/init.d/rg-full-restore", "etc/rc.d/S10rg-full-restore",
             "etc/rg500l/release-keys", "etc/rg500l/simulated", "etc/dropbear/authorized_keys",
             "etc/rg500l/macs", "root/.ssh/authorized_keys", "etc/rg500l/abhealth.sig",
             "usr/sbin/rg-abhealth", *inputs.TRIAL)
LUCI = HERE / "packages/luci-app-rg500l/files"
SLOT_FILES = {
    "usr/libexec/rpcd/rgslots": 0o755,
    "usr/share/luci/menu.d/rg500l-slots.json": 0o644,
    "usr/share/rpcd/acl.d/rgslots.json": 0o644,
    "www/luci-static/resources/view/rg500l/slots.js": 0o644,
}
OVERLAY = {
    **{path: (LUCI / path, mode) for path, mode in SLOT_FILES.items()},
    "etc/hotplug.d/power_supply/90-rg-controls":
        (HERE / "files/etc/hotplug.d/power_supply/90-rg-controls", 0o644),
    "etc/hotplug.d/iface/90-rg-controls":
        (HERE / "files/etc/hotplug.d/iface/90-rg-controls", 0o644),
    "etc/rg-led-status": (HERE / "files/etc/rg-led-status", 0o755),
    "usr/sbin/rg-ports": (HERE / "files/usr/sbin/rg-ports", 0o755),
    "etc/init.d/rg-abhealth": (SRC / "rg-abhealth", 0o755),
    "lib/rg500l/config.sh": (SRC / "identity.sh", 0o644),
    "lib/rg500l/download-check": (SRC / "download-check", 0o700),
    "etc/init.d/rg-identity": (SRC / "rg-identity", 0o755),
    "lib/upgrade/platform.sh": (HERE / "files/lib/upgrade/platform.sh", 0o755),
    "sbin/sysupgrade": (SRC / "sysupgrade", 0o755),
    "www/luci-static/resources/view/system/flash.js": (SRC / "flash.js", 0o644),
    "usr/libexec/rg500l/sensors": (HERE / "packages/rg500l-modem/files/usr/libexec/rg500l/sensors", 0o755),
    "etc/init.d/rg-modem": (HERE / "packages/rg500l-modem/files/etc/init.d/rg-modem", 0o755),
    "usr/libexec/rg500l/modem": (HERE / "packages/rg500l-modem/files/usr/libexec/rg500l/modem", 0o755),
    "usr/libexec/rg500l/session": (HERE / "packages/rg500l-modem/files/usr/libexec/rg500l/session", 0o755),
    "lib/netifd/proto/rg500l.sh": (HERE / "packages/rg500l-modem/files/lib/netifd/proto/rg500l.sh", 0o755),
    "www/luci-static/resources/rg500l/metrics.js":
        (HERE / "packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/metrics.js", 0o644),
}


def procd(folder):
    archive = image.TREE / "dl/procd-2026.12.09~bcbe3eda.tar.zst"
    require(fullimage.sha(upgrade.read(archive, 1 << 20)) == PROCD, "unexpected procd source")
    base = folder / "procd-src"
    base.mkdir(mode=0o700)
    subprocess.run(["tar", "-xf", archive, "--strip-components=1"], cwd=base, check=True)
    subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0", "-i",
                    HERE / "target/procd-download.patch"], cwd=base, check=True)
    system = base / "system.c"
    code = system.read_text()
    start = code.index("static int system_reboot_download(")
    end = code.index("\n}", start) + 2
    code = code[:start] + '#include "dual-download.h"\n' + code[end:]
    block = code.index("\n{", code.index("static int sysupgrade(")) + 2
    system.write_text(code[:block] + "\n\treturn UBUS_STATUS_NOT_SUPPORTED;\n" + code[block:])
    shutil.copyfile(SRC / "dual-download.h", base / "dual-download.h")
    cc, env = ubiprobe.toolchain()
    usr = image.TREE / "staging_dir" / install.TARGET / "usr"
    env["STAGING_DIR"] = str(usr.parent)
    inputs_c = ("procd.c signal.c state.c hotplug-dispatch.c inittab.c rcS.c ubus.c system.c "
                "sysupgrade.c service/service.c service/instance.c service/validate.c "
                "service/trigger.c service/watch.c service/vrf.c utils/utils.c utils/cgroup.c "
                "watchdog.c plug/coldplug.c plug/hotplug.c initd/mkdev.c").split()
    subprocess.run([cc, "-std=gnu99", "-Os", "-s", "-Wall", "-Werror", "-Wmissing-declarations",
                    "-DHAS_UDEBUG", "-DSECCOMP_SUPPORT", '-DEARLY_PATH="/usr/sbin:/usr/bin:/sbin:/bin"',
                    "-D_FORTIFY_SOURCE=1", "-fstack-protector-strong", "-fPIE", "-pie",
                    "-Wl,-z,relro,-z,now", "-I", usr / "include", *inputs_c,
                    "-L", usr / "lib", "-lubox", "-lubus", "-ljson-c", "-lblobmsg_json",
                    "-ljson_script", "-ludebug", "-o", "procd"], cwd=base, env=env,
                   check=True, timeout=120)
    data = upgrade.read(base / "procd", 512 << 10)
    require(b"/rom/lib/rg500l/download-check\0" in data and b"reboot_download\0" in data,
            "missing guarded download handler")
    return data


def candidate_shadow(squash):
    with upgrade.memory(squash) as fd:
        template = inputs._read(fd, "etc/shadow", 8192)
    require(fullimage.sha(template) == inputs.RELEASE_SHADOW, "unexpected model 6 account table")
    return identity.root_shadow(template)


def build_root(folder, squash, public, daemon, *, peer=False):
    stage = folder / "overlay"
    stage.mkdir(mode=0o700)
    overlay = OVERLAY.copy()
    if peer:
        install.put(stage / "etc/rg500l/peer", b"trial-b\n", 0o444)
        del overlay["lib/rg500l/download-check"], overlay["etc/init.d/rg-abhealth"]
    _stage(stage, overlay, daemon)
    shadow = candidate_shadow(squash)
    result = _pack(folder, squash, public, shadow, MODEL)
    _check_candidate(result, overlay, peer, public, shadow, daemon)
    print("PASS clean SquashFS", len(result))
    return result


def _stage(stage, overlay, daemon):
    for dest, (src, mode) in overlay.items():
        data = upgrade.read(src, 1 << 20)
        if dest.endswith(".json"):
            require(isinstance(json.loads(data), dict), f"expected JSON object in {dest}")
        elif not dest.endswith(".js"):
            subprocess.run(["sh", "-n"], input=data, check=True)
        install.put(stage / dest, data, mode)
    adb.stage(stage)
    install.put(stage / "sbin/procd", daemon, 0o755)


def _pack(folder, squash, public, shadow, model):
    stage = folder / "overlay"
    install.put(stage / "etc/shadow", shadow, 0o600)
    install.put(stage / "etc/rg500l/model", model, 0o600)
    install.put(stage / "etc/rg500l/maintenance.pub", upgrade.read(public, 4096), 0o444)
    (folder / "v6.sqfs").write_bytes(squash)
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(fullimage.EPOCH),
               UNPACK=inputs._tool("unsquashfs4"), PACK=inputs._tool("mksquashfs4"),
               PYTHON=sys.executable, PYTHONPATH=str(HERE.parent))
    subprocess.run(["fakeroot", "--", "sh", SRC / "assemble.sh"], cwd=folder, env=env,
                   check=True, timeout=180)
    return root.aligned_squash(upgrade.read(folder / "clean.sqfs", 16 << 20))


def _check_candidate(result, overlay, peer, public, shadow, daemon):
    with upgrade.memory(result) as fd:
        links = {"etc/rc.d/S10rg-identity": "../init.d/rg-identity",
                 "etc/rc.d/S99rg-abhealth": "../init.d/rg-abhealth"}
        if peer:
            del links["etc/rc.d/S99rg-abhealth"]
        adb.check_root(fd)
        indexed = inputs._entries(fd, (*FORBIDDEN, *OVERLAY, *links, "etc/rc.d/S99rg-abhealth",
                                       "etc/rg500l/peer", "sbin/procd", "etc/shadow"))
        if peer:
            require(not set(indexed) & {"etc/rc.d/S99rg-abhealth", "etc/init.d/rg-abhealth",
                                        "lib/rg500l/download-check"} and
                    inputs._read(fd, "etc/rg500l/peer", 16) == b"trial-b\n", "bad B policy")
        else:
            require("etc/rg500l/peer" not in indexed, "B marker on A")
        for name, target in links.items():
            inputs._link(indexed, name, target)
        for name in ("etc", "usr", "lib", "sbin", "www", "www/luci-static/resources/view/rg500l"):
            require(indexed[name][0] == "drwxr-xr-x", "incorrect root directory permissions")
        require(not set(indexed) & set(FORBIDDEN), "unexpected old profile, identity or trial")
        for dest, (src, mode) in overlay.items():
            inputs._file(indexed, dest, executable=bool(mode & 0o100))
            require(inputs._read(fd, dest, 1 << 20) == src.read_bytes(), f"changed {dest}")
        require(inputs._read(fd, "sbin/procd", 512 << 10) == daemon and
                inputs._read(fd, "etc/rg500l/model", 128) == MODEL and
                inputs._read(fd, "etc/rg500l/maintenance.pub", 4096) == public.read_bytes() and
                indexed["etc/shadow"][0] == "-rw-------" and
                inputs._read(fd, "etc/shadow", 8192) == shadow,
                "unexpected management identity")


RELEASE_OVERLAY = {name: value for name, value in OVERLAY.items()
                   if name not in ("etc/init.d/rg-abhealth", "lib/rg500l/download-check")}
RELEASE_OVERLAY["etc/init.d/rg-identity"] = (SRC / "ab-identity", 0o755)
RELEASE_FORBIDDEN = (*FORBIDDEN, "etc/rg500l/peer", "etc/init.d/rg-abhealth",
                     "etc/rc.d/S99rg-abhealth", "etc/rg500l-restore",
                     "etc/rg500l-restore.failed", "etc/rg500l-restore.running")
RELEASE_PROGRAMS = ("usr/sbin/rg-ab", "etc/init.d/rg-ab", "lib/rg500l/ab-config",
                    "lib/rg500l/ab-config-data", "lib/rg500l/download-check")


PPE_DEFAULTS = "etc/uci-defaults/99-rg500l-ppe"
MODULE_DIR = "lib/modules/6.18.67"
FLASH_ACL = "usr/share/rpcd/acl.d/luci-mod-system.json"
OTA_RUNTIME = {
    "bin/uclient-fetch": (1024, True),
    "lib/libustream-ssl.so": (1024, False),
    "etc/ssl/certs/ca-certificates.crt": (1, False),
    "opt/rg500l/vendor/usr/bin/mipc_wan_cli": (1024, True),
}


def local_upgrade_acl(raw):
    # The stock file.exec ACL includes a complete sysupgrade command.
    # Replacing its web page alone leaves that invocation available to RPC.
    acl = json.loads(raw)
    for level in ("read", "write"):
        grant = acl["luci-mod-system-flash"][level]
        grant["file"] = {cmd: modes for cmd, modes in grant["file"].items()
                         if cmd.split(" ", 1)[0] != "/sbin/sysupgrade"}
    return (json.dumps(acl, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


# Add the network tools omitted from the signed cellular 6 base. BusyBox,
# libc and libgcc_s are already present in its authenticated vendor closure.
MODEM_NET_FILES = ("usr/libexec/ip-full", "usr/lib/libbpf.so.1.2.2",
                   "usr/lib/libelf-0.189.so", "usr/lib/libz.so.1.2.13")
MODEM_NET_LINKS = {"sbin/ip": "../usr/libexec/ip-full", "sbin/ifconfig": "../bin/busybox",
                   "usr/lib/libbpf.so.1": "libbpf.so.1.2.2", "usr/lib/libelf.so.1": "libelf-0.189.so",
                   "usr/lib/libz.so.1": "libz.so.1.2.13"}


def modem_net_files():
    volume, _ = ubi.original("a")
    with upgrade.memory(volume) as fd:
        return {inputs.VENDOR + "/" + name: (inputs._read(fd, name, 1 << 20), 0o755)
                for name in MODEM_NET_FILES}


def release_overlay(serial):
    if serial < 10:
        return RELEASE_OVERLAY
    modem = HERE / "packages/rg500l-modem/files"
    view = "www/luci-static/resources/view/rg500l/status.js"
    link = "www/luci-static/resources/rg500l/link.js"
    overlay = RELEASE_OVERLAY | {"sbin/sysupgrade": (SRC / "ab-sysupgrade", 0o755),
                                 "usr/libexec/rg500l/mount": (modem / "usr/libexec/rg500l/mount", 0o755),
                                 "usr/libexec/rpcd/rg500l": (modem / "usr/libexec/rpcd/rg500l", 0o755),
                                 view: (LUCI / view, 0o644), link: (LUCI / link, 0o644)}
    if serial >= ubiprobe.PPE_SERIAL:
        overlay[PPE_DEFAULTS] = (SRC / "99-rg500l-ppe", 0o755)
    return overlay


def build_release_root(folder, squash, public, daemon, slot, serial, batch, shadow, *, extras):
    from . import abrelease, abtools
    expected = abrelease.marker(serial, batch, slot)
    require(set(extras) == set(RELEASE_PROGRAMS), "incomplete or unexpected release programs")
    for name, (data, mode) in extras.items():
        require(isinstance(data, bytes) and data and mode in (0o700, 0o755),
                f"unsafe release component: {name}")
    with upgrade.memory(squash) as fd:
        template = inputs._read(fd, "etc/shadow", 8192)
        if serial >= 10:
            acl = local_upgrade_acl(inputs._read(fd, FLASH_ACL, 65536))
    require(fullimage.sha(template) == inputs.RELEASE_SHADOW and
            re.sub(rb"^root:[^:\n]*:", b"root::", shadow, flags=re.M) ==
            re.sub(rb"^root:[^:\n]*:", b"root::", template, flags=re.M),
            "unexpected release account table")
    stage = folder / "overlay"
    stage.mkdir(mode=0o700)
    _stage(stage, release_overlay(serial), daemon)
    if serial >= ubiprobe.PPE_SERIAL:
        for name, data in ubiprobe.release_ppe_modules().items():
            install.put(stage / MODULE_DIR / name, data, 0o644)
    if serial >= 10:
        install.put(stage / FLASH_ACL, acl, 0o644)
        for name, (blob, mode) in modem_net_files().items():
            install.put(stage / name, blob, mode)
        for name, target in MODEM_NET_LINKS.items():
            link = stage / inputs.VENDOR / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target)
    install.put(stage / "etc/rg500l/release", expected, 0o444)
    tools = abtools.files()
    for name, (data, mode) in (extras | tools).items():
        install.put(stage / name, data, mode)
    result = _pack(folder, squash, public, shadow, abrelease.MODEL)
    with upgrade.memory(result) as fd:
        supplied = extras | {"sbin/procd": (daemon, 0o755)}
        require(_check_release(fd, public, expected, tools, supplied) == shadow,
                "account table changed during assembly")
    return result


def check_release_root(fd, public, expected):
    from . import abbuild, abtools
    return _check_release(fd, public, expected, abtools.files(), abbuild.scripts())


def _check_release(fd, public, expected, tools, supplied):
    from . import abrelease, abtools
    serial_text, batch, slot = expected.decode("ascii").splitlines()
    serial = int(serial_text)
    require(abrelease.marker(serial, batch, slot) == expected, "bad release marker")
    adb.check_root(fd)
    files = {name: (upgrade.read(src, 1 << 20), mode)
             for name, (src, mode) in release_overlay(serial).items()}
    files.update(tools)
    files.update({
        "etc/rg500l/model": (abrelease.MODEL, 0o600),
        "etc/rg500l/release": (expected, 0o444),
        "etc/rg500l/maintenance.pub": (upgrade.read(public, 4096), 0o444),
    })
    links = {"etc/rc.d/S10rg-identity": "../init.d/rg-identity",
             "etc/rc.d/S99rg-ab": "../init.d/rg-ab"}
    programs = (*RELEASE_PROGRAMS, "sbin/procd")
    required = inputs.MANAGEMENT | inputs.MODEM
    if serial >= 10:
        required.update(OTA_RUNTIME)
        files.update(modem_net_files())
        links.update({inputs.VENDOR + "/" + name: target for name, target in MODEM_NET_LINKS.items()})
    modules = {}
    forbidden = RELEASE_FORBIDDEN
    if serial >= ubiprobe.PPE_SERIAL:
        modules = {f"{MODULE_DIR}/{name}": digest for name, digest in ubiprobe.PPE_MODULE_SHA256.items()}
        required[inputs.VENDOR + "/usr/bin/ql_datacall"] = (1024, True)
    else:
        forbidden = (*forbidden, PPE_DEFAULTS)
    index = inputs._entries(fd, (*forbidden, *files, *links, *programs, "etc/shadow",
                                 *adb.PATHS, *required, *modules))
    require(not set(index).intersection(forbidden), "stale release files")
    for name, digest in modules.items():
        size = inputs._file(index, name, maximum=1 << 20)
        require(index[name][0] == "-rw-r--r--" and fullimage.sha(inputs._read(fd, name, size)) == digest,
                f"wrong resident PPE module: {name}")
    for name, target in links.items():
        inputs._link(index, name, target)
    for name in ("etc", "usr", "lib", "sbin", "www", "www/luci-static/resources/view/rg500l",
                 abtools.PREFIX, abtools.PREFIX + "/bin", abtools.PREFIX + "/lib"):
        require(index[name][0] == "drwxr-xr-x", f"unsafe directory: {name}")
    for name, (minimum, executable) in required.items():
        inputs._file(index, name, minimum=minimum, executable=executable)
    if serial >= 10:
        manager = index.get("usr/sbin/rg-ab")
        require(manager and manager[0] == "-rwx------", "archive receiver must be root-only")
        acl = inputs._read(fd, FLASH_ACL, 65536)
        require(index[FLASH_ACL][0] == "-rw-r--r--" and acl == local_upgrade_acl(acl),
                "unsafe LuCI sysupgrade permission")
    # The split modem supervisor ships from source, not from the model 6 package.
    for name in ("etc/init.d/rg-modem", "usr/libexec/rg500l/modem", "usr/libexec/rg500l/session"):
        inputs._file(index, name, minimum=16, executable=True)
    for name in adb.PATHS:
        mode = 0o755 if name in adb.SCRIPTS or name == adb.DAEMON else 0o644
        require(index[name][0] == stat.filemode(stat.S_IFREG | mode), f"unsafe {name}")
    for name, (data, mode) in files.items():
        inputs._file(index, name)
        require(index[name][0] == stat.filemode(stat.S_IFREG | mode) and
                inputs._read(fd, name, len(data)) == data, f"changed release file: {name}")
    for name in programs:
        inputs._file(index, name, executable=True)
        data = inputs._read(fd, name, 4 << 20)
        require(index[name][0] in ("-rwx------", "-rwxr-xr-x"), f"unsafe {name}")
        if name in supplied:
            original, mode = supplied[name]
            require(data == original and index[name][0] == stat.filemode(stat.S_IFREG | mode),
                    f"changed program: {name}")
        if name == "sbin/procd":
            abtools.arm64(data)
            require(index[name][0] == "-rwxr-xr-x" and
                    b"/rom/lib/rg500l/download-check\0" in data and b"reboot_download\0" in data,
                    "missing guarded download handler")
        elif name == "usr/sbin/rg-ab" or data.startswith(b"\x7fELF"):
            abtools.arm64(data)
        else:
            require(data.partition(b"\n")[0] in (b"#!/bin/sh", b"#!/bin/sh /etc/rc.common",
                                                   b"#!/rom/bin/sh", b"#!/rom/bin/busybox sh") and
                    (name != "lib/rg500l/download-check" or data != (SRC / "download-check").read_bytes()
                     or b"/rom/usr/sbin/rg-ab" in data),
                    f"bad or obsolete release script: {name}")
            subprocess.run(["sh", "-n"], input=data, check=True, timeout=10)
    return release_shadow(fd, index)


def release_shadow(fd, index):
    inputs._file(index, "etc/shadow", maximum=8192)
    shadow = inputs._read(fd, "etc/shadow", 8192)
    require(index["etc/shadow"][0] == "-rw-------" and
            len(re.findall(rb"^root:", shadow, re.M)) == 1 and
            re.search(rb"^root:\$6\$[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}:", shadow, re.M),
            "invalid release login")
    return shadow


def build(package, accepted, backup, output, *, peer=False):
    """Only sign an in-process derivation of the accepted A and original B."""
    identity.trial_secret()
    require(not os.path.lexists(output), "new private output required")
    parent = mtdpolicy.private_dir(output.parent)
    pins, approved, kernel = abhealth.references(package, accepted, backup)
    require(kernel == abhealth.KERNEL and approved == abupdate.A_VOLUME, "wrong AB baseline")
    old, squash, _ = dual.components(package)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        secret, pub = tmp / "helper.key", tmp / "helper.pub"
        subprocess.run([upgrade.USIGN, "-G", "-s", secret, "-p", pub], check=True, timeout=10)
        policy = mtdpolicy.peer_policy() if peer else dual.policy()
        clean = build_root(tmp, squash, pub, procd(tmp), peer=peer)
        raw, sig, digest = root.signed(clean, peer=peer)
        volume = ubi.root_volume(raw, fresh=True)
        require(len(volume) == 24 * ubi.LEB and digest != approved, "changed AB layout")
        ubi.verify_original(volume, sig, digest)
        media = abupdate._format_media(clean, volume)
        out = tmp / "result"
        out.mkdir(mode=0o700)
        install.put(out / upgrade.ROOT, media, 0o600)
        dual.verify_media(out / upgrade.ROOT, volume)
        print("PASS atomic layout and root signature", digest)
        ramdisk = dual.initramfs(tmp, clean, volume, clean=True, peer=peer)
        if not peer:
            require(fullimage.sha((tmp / "preinit").read_bytes()) == abhealth.NATIVE_PREINIT,
                    "unexpected resident preinit")
        native = ubiprobe.link_kernel(tmp, ramdisk, policy=policy, model_kernel=old, peer=peer,
                                      dev_usb=True)
        key = fullimage.sha(native)
        dtb = early.resident_tree(key, volume, policy, peer=peer)
        boot = image.sign(native, dtb)
        require(image.validated(boot, dtb) == native, "invalid resident boot")
        if not peer:
            pins[27] = device.padded_digest(boot, 32 << 20)
            pins[28] = device.padded_digest(sig, 1 << 20)
            guard = abhealth.compile_helper(tmp, (pins, digest, key), clean=True)
            signature = upgrade.sign(guard, secret)
            upgrade.check_signature(guard, signature, pub)
            install.put(out / "rg-abhealth", guard, 0o600)
            install.put(out / "abhealth.sig", signature, 0o600)
        secret.unlink()
        for filename, data in ((upgrade.SIG, sig), (upgrade.BOOT, boot),
                               ("kernel.sha256", (key + "\n").encode())):
            install.put(out / filename, data, 0o600)
        sums = "".join(f"{fullimage.sha(p.read_bytes())}  {p.name}\n" for p in sorted(out.iterdir()))
        install.put(out / "SHA256SUMS", sums.encode(), 0o600)
        require(not os.path.lexists(output), "destination changed")
        out.rename(output)
    print("PASS offline AB256 model 7", "B trial" if peer else "A", "kernel", key)
    print("Private manifest SHA256", fullimage.sha(sums.encode()))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for field in ("package", "accepted", "backup", "output"):
        parser.add_argument(field, type=lambda name: Path(name).absolute())
    parser.add_argument("--peer-trial", action="store_true",
                        help="laboratory-only B, no confirmation, download or misc write")
    args = parser.parse_args()
    build(args.package, args.accepted, args.backup, args.output, peer=args.peer_trial)
