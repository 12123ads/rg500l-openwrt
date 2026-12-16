"""Host-side trust checks for a single-slot A-only root and its signed boot.

Nothing here reads a device, extracts the upload or takes a path from a
package.  ``inspect_root`` reads the actual SquashFS through the locked
``unsquashfs4`` and returns the revision and this unit's identity digest.
``check_boot`` reproduces the LK envelope, the signed device tree, the DT
``chosen`` kernel identity and the embedded initramfs.  Production layouts
only: the QEMU board is rejected here and uses its own simulated checks.
"""
import base64
import binascii
import hashlib
from pathlib import PurePosixPath
import posixpath
import os
import re
import resource
import subprocess

from kernel import mtk, pack
from kernel.mtk import require
from .. import image, root, ubi, upgrade

__all__ = ("SIM_BOARD", "inspect_root", "check_boot")

SIM_BOARD = "rg500l-sim"
ROOT_SIGNATURE = 3680  # vendor detached root signature, no partition padding
LIMIT = image.DT_ADDR - image.LOAD_ADDR
MAX_HOOK = 1 << 20
MAX_BINARY = 16 << 20
RELEASE_DIR = "etc/rg500l/release-keys"
PROFILE = "etc/rg500l-test-version"
TRIAL = ("etc/rg500l-trial", "lib/preinit/01_rg500l_trial")

MANAGEMENT = {
    # LuCI over HTTPS plus its SSH login.  The ACL is the file the single-slot
    # page patches; requiring it keeps a stripped root from passing.
    "usr/sbin/dropbear": (1024, False),
    "usr/sbin/uhttpd": (1024, False),
    "www/luci-static/resources/luci.js": (1024, False),
    "usr/share/rpcd/acl.d/luci-mod-system.json": (2, False),
}
MODEM = {
    "lib/netifd/proto/rg500l.sh": (16, True),
    "usr/libexec/rpcd/rg500l": (16, True),
    "etc/init.d/rg-modem": (16, True),
    "opt/rg500l/vendor/usr/bin/ql_datacall": (1024, False),
}
HOOKS = (
    "lib/upgrade/platform.sh",
    "lib/rg500l/config.sh",
    "etc/init.d/rg-full-restore",
    "etc/rc.d/S10rg-full-restore",
    "sbin/rgfull",
)


def _tool(name):
    local = upgrade.HOST / name
    if local.is_file():
        return str(local)
    from shutil import which
    found = which(name)
    require(found, f"{name} is required")
    return found


def _entries(fd, paths):
    """Type, size and link target of every path, without extracting.

    The locked unsquashfs prints ancestors as well; only exact relative names
    are kept.  A missing path simply has no entry.
    """
    result = subprocess.run(
        [_tool("unsquashfs4"), "-processors", "1", "-strict-errors",
         "-no-wildcards", "-ll", upgrade.proc(fd), *paths],
        pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    require(result.returncode == 0, "cannot list the SquashFS")
    prefix = "squashfs-root/"
    entries = {}
    for line in result.stdout.decode("utf-8", "surrogateescape").splitlines():
        fields = line.split(None, 5)
        require(len(fields) == 6 and re.fullmatch(r"[-dl][-rwxsStT]{9}", fields[0]),
                "unexpected SquashFS listing")
        mode, _, size, _, _, rest = fields
        target = None
        if " -> " in rest:
            rest, target = rest.split(" -> ", 1)
        if rest == prefix.rstrip("/"):
            continue
        require(rest.startswith(prefix), "unexpected SquashFS path")
        name = rest[len(prefix):]
        require(name not in entries and re.fullmatch(r"[0-9]+", size),
                "duplicate or invalid SquashFS entry")
        entries[name] = (mode, int(size), target)
    return entries


def _file(entries, name, *, executable=False, minimum=1, maximum=None):
    info = entries.get(name)
    require(info is not None, f"missing {name}")
    mode, size, target = info
    require(mode[0] == "-" and target is None, f"not a regular file: {name}")
    require(size >= minimum, f"empty or short {name}")
    require(maximum is None or size <= maximum, f"oversized {name}")
    require(not executable or mode[3] == "x", f"not executable: {name}")
    return size


def _link(entries, name, target):
    info = entries.get(name)
    require(info is not None and info[0][0] == "l" and info[2] == target,
            f"unexpected {name} link")


def _read(fd, name, limit):
    """One bounded ``unsquashfs -cat`` into a private anonymous file."""
    with upgrade.memory(b"") as out:
        def cap():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        result = subprocess.run(
            [_tool("unsquashfs4"), "-processors", "1", "-strict-errors",
             "-no-wildcards", "-cat", upgrade.proc(fd), name],
            pass_fds=(fd,), stdout=out, stderr=subprocess.DEVNULL, timeout=30,
            preexec_fn=cap)
        require(result.returncode == 0, f"cannot read {name}")
        size = os.fstat(out).st_size
        require(0 < size <= limit, f"invalid {name}")
        return os.pread(out, size, 0)


def _public_key(keyname, key):
    """A usign public key is Ed25519 plus its eight byte key id."""
    require(isinstance(keyname, str) and re.fullmatch(r"[0-9a-f]{16}", keyname),
            "invalid release key name")
    require(isinstance(key, bytes) and 64 <= len(key) <= 1024, "invalid release public key")
    lines = key.split(b"\n")
    require(len(lines) == 3 and not lines[2]
            and lines[0].startswith(b"untrusted comment: "), "invalid release public key")
    try:
        blob = base64.b64decode(lines[1], validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("invalid release public key") from None
    require(base64.b64encode(blob) == lines[1] and len(blob) == 42
            and blob[:2] == b"Ed" and blob[2:10].hex() == keyname,
            "release key does not match its fingerprint")


def _mac(name, data):
    require(re.fullmatch(rb"[0-9a-f]{2}(?::[0-9a-f]{2}){5}\n", data), f"invalid {name}")
    raw = bytes.fromhex(data[:-1].decode("ascii").replace(":", ""))
    require(raw[0] & 1 == 0 and raw[0] & 2 == 2, f"invalid {name}")
    return raw


def _release(data, revision):
    fields = {}
    for line in data.splitlines():
        match = re.fullmatch(rb"DISTRIB_([A-Z0-9_]+)='([^']*)'", line)
        require(match and match[1] not in fields, "unexpected release fields")
        fields[match[1]] = match[2]
    require(fields.get(b"ID") == b"OpenWrt" and fields.get(b"RELEASE") == b"SNAPSHOT"
            and fields.get(b"TARGET") == b"mediatek/mt6890"
            and fields.get(b"REVISION") == revision.encode(), "wrong release fields")


MODEL = "etc/rg500l/model"
VENDOR = "opt/rg500l/vendor"


def _runtime(fd, entries, model):
    from . import runtime

    source = model.runtime_source.absolute()
    require(source.resolve() == source and ".." not in source.parts, "runtime path")
    manifest = runtime._manifest(source)
    prefix = VENDOR + "/"
    required = runtime.MOUNTS | {"usr/lib"}
    dirs = required | {str(parent) for name in manifest.keys() | required
                       for parent in PurePosixPath(name).parents if str(parent) != "."}
    actual = {name[len(prefix):] for name in entries if name.startswith(prefix)}
    require(actual == dirs | manifest.keys() | runtime.ALIASES.keys(), "runtime file set")
    require(entries[VENDOR][0][0] == "d" and
            all(entries[prefix + name][0][0] == "d" for name in dirs), "runtime directories")
    for name, target in runtime.ALIASES.items():
        _link(entries, prefix + name, target)
    for name, meta in manifest.items():
        path = prefix + name
        if "link" in meta:
            _link(entries, path, posixpath.relpath(meta["link"], posixpath.dirname(name)))
            continue
        size = _file(entries, path, maximum=MAX_BINARY)
        require(size == meta["bytes"], "runtime size")
        blob = _read(fd, path, size)
        mode = "-rwxr-xr-x" if blob.startswith(b"\x7fELF") else "-rw-r--r--"
        require(entries[path][0] == mode and hashlib.sha256(blob).hexdigest() == meta["sha256"],
                "runtime digest or permissions")


def _model_root(fd, entries, model, binary):
    marker = f"{model.profile}\n{model.mode}\n{model.version}\n".encode()
    _file(entries, MODEL, maximum=64)
    require(_read(fd, MODEL, 64) == marker, "model marker")
    require(f"RG500L-v2:{model.profile}:{model.version}\0".encode() in binary,
            "incompatible model upgrader")
    _file(entries, "etc/shadow", maximum=65536)
    rows = [line.split(b":") for line in _read(fd, "etc/shadow", 65536).splitlines()
            if line.split(b":", 1)[0] == b"root"]
    require(len(rows) == 1 and len(rows[0]) == 9
            and rows[0][1] == model.password_hash.encode(), "root credentials")
    for name in entries:
        leaf = name.rsplit("/", 1)[-1]
        require(not leaf.startswith(("authorized_keys", "ssh_host_", "dropbear_"))
                and name not in ("etc/uhttpd.crt", "etc/uhttpd.key",
                                 "etc/rg500l/seed", "etc/rg500l/macs"),
                "preinstalled device credentials")
    addresses = {}
    for port in ("eth0", "eth1", "usb0", "host"):
        path = "etc/rg500l/" + port
        if model.mode == "generic":
            require(path not in entries, "preinstalled device address")
        else:
            _file(entries, path, minimum=18, maximum=18)
            data = _read(fd, path, 18)
            _mac(port, data)
            require(data == (model.addresses[port] + "\n").encode(), "wrong migration identity")
            addresses[port] = data
    if model.profile == "management":
        require(VENDOR not in entries, "unexpected modem runtime")
    else:
        for name, (minimum, executable) in MODEM.items():
            _file(entries, name, executable=executable, minimum=minimum)
        _runtime(fd, entries, model)
    if addresses:
        return hashlib.sha256(addresses["usb0"] + addresses["host"]).hexdigest()
    return None


def inspect_root(squash, layout, keyname, key, *, model=None):
    """Verify the trusted read-only root and return (revision, unit_sha256).

    ``squash`` is the SquashFS file or the page-aligned bytes produced by
    ``root.aligned_squash``; the LEB-padded volume belongs to check_boot.
    ``keyname`` is the ``usign -F`` fingerprint and ``key`` is that public key.
    ``unit_sha256`` is sha256(usb0 bytes + host bytes), in that order.
    """
    require(type(squash) is bytes and isinstance(key, bytes), "invalid root input")
    require(getattr(layout, "target", None) == "mediatek/mt6890", "invalid layout")
    board = getattr(layout, "board", None)
    require(isinstance(board, str), "invalid layout")
    _public_key(keyname, key)
    aligned = root.aligned_squash(squash)
    paths = (RELEASE_DIR, "etc/openwrt_release", "etc/openwrt_version",
             "etc/rg500l/usb0", "etc/rg500l/host", PROFILE, *TRIAL, *HOOKS,
             *MANAGEMENT, *MODEM, MODEL)
    if model is not None:
        from ..fullimage import ModelPolicy, load_layout, simulation_layout
        require(isinstance(model, ModelPolicy) and
                (layout == simulation_layout() or layout == load_layout()), "model layout")
        paths = ("etc", "root", VENDOR, *HOOKS[:2], "sbin/rgfull", *MANAGEMENT,
                 "lib/preinit/01_rg500l_trial", *(p for p in MODEM if not p.startswith(("etc/", "opt/"))))
    with upgrade.memory(aligned) as fd:
        entries = _entries(fd, paths)
        required = entries.get(RELEASE_DIR)
        require(required is not None and required[0][0] == "d", "missing release keys")
        prefix = RELEASE_DIR + "/"
        keys = {name: info for name, info in entries.items() if name.startswith(prefix)}
        require(set(keys) == {prefix + keyname}, "unexpected release keys")
        _file(entries, prefix + keyname, maximum=1024)
        require(_read(fd, prefix + keyname, 1024) == key, "unexpected release key")

        for name in ("lib/upgrade/platform.sh", "lib/rg500l/config.sh"):
            _file(entries, name, maximum=MAX_HOOK)
        _file(entries, "etc/init.d/rg-full-restore", executable=True, maximum=MAX_HOOK)
        _file(entries, "sbin/rgfull", executable=True, maximum=MAX_BINARY)
        _link(entries, "etc/rc.d/S10rg-full-restore", "../init.d/rg-full-restore")

        platform = _read(fd, "lib/upgrade/platform.sh", MAX_HOOK)
        for marker in (b"REQUIRE_IMAGE_METADATA", b"REQUIRE_IMAGE_SIGNATURE",
                       b"platform_check_image", b"platform_do_upgrade", b"/sbin/rgfull"):
            require(marker in platform, f"platform hook missing {marker.decode()}")
        restore = _read(fd, "etc/init.d/rg-full-restore", MAX_HOOK)
        require(b"START=10" in restore and b"RG-FULL restore failed" in restore,
                "restore hook is not wired")
        config = _read(fd, "lib/rg500l/config.sh", MAX_HOOK)
        for marker in (b"rg_save_config", b"rg_check_config", b"rg_restore_config"):
            require(marker in config, f"config hook missing {marker.decode()}")
        binary = _read(fd, "sbin/rgfull", MAX_BINARY)
        require(binary[:4] == b"\x7fELF", "rgfull is not a native binary")

        for name, (minimum, executable) in MANAGEMENT.items():
            _file(entries, name, executable=executable, minimum=minimum)
        require(all(name not in entries for name in TRIAL), "trial root")

        version = _read(fd, "etc/openwrt_version", 64)
        require(re.fullmatch(rb"r[0-9]+-[0-9a-f]{7,40}\n", version), "invalid revision")
        revision = version[:-1].decode("ascii")
        _release(_read(fd, "etc/openwrt_release", 4096), revision)

        if model is not None:
            require(revision == upgrade.VERSION, "wrong model revision")
            if board == SIM_BOARD:
                require(_read(fd, PROFILE, 16) in (b"old\n", b"new\n"), "simulation version")
            else:
                require(PROFILE not in entries and "etc/rg500l/simulated" not in entries,
                        "simulation root cannot ship")
            return revision, _model_root(fd, entries, model, binary)
        require(MODEL not in entries, "explicit model policy required")
        _file(entries, "etc/rg500l/usb0", minimum=18, maximum=18)
        _file(entries, "etc/rg500l/host", minimum=18, maximum=18)
        usb = _read(fd, "etc/rg500l/usb0", 64)
        host = _read(fd, "etc/rg500l/host", 64)
        require(_mac("usb0 address", usb) != _mac("host address", host),
                "duplicate unit addresses")

        if board == SIM_BOARD:
            require(_read(fd, PROFILE, 16) in (b"old\n", b"new\n"),
                    "wrong simulation root identity")
        else:
            require(PROFILE not in entries, "simulation root cannot ship")
            for name, (minimum, executable) in MODEM.items():
                _file(entries, name, executable=executable, minimum=minimum)
    return revision, hashlib.sha256(usb + host).hexdigest()


def _chosen(dtb):
    with upgrade.memory(dtb) as fd:
        result = subprocess.run(
            ["fdtget", "-t", "s", upgrade.proc(fd), "/chosen", "rg500l,kernel-sha256"],
            pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    require(result.returncode == 0, "missing chosen kernel identity")
    lines = result.stdout.decode("ascii", "replace").splitlines()
    require(len(lines) == 1 and re.fullmatch(r"[0-9a-f]{64}", lines[0]),
            "invalid chosen kernel identity")
    return lines[0]


def check_boot(boot, sig, volume, layout, dtb, initramfs):
    """Cross-check the signed LK boot, root signature and build initramfs.

    ``volume`` is the complete LEB-padded logical root.  ``dtb`` is the DTB
    generated by the trusted single-slot source and ``initramfs`` the gzip
    cpio it produced for this exact volume.  Returns the native kernel.
    """
    require(type(boot) is bytes and type(sig) is bytes and type(volume) is bytes
            and type(dtb) is bytes and type(initramfs) is bytes, "invalid boot input")
    require(getattr(layout, "board", None) != SIM_BOARD, "production boot required")
    require(getattr(layout, "target", None) == "mediatek/mt6890", "invalid layout")
    require(0 < len(volume) and len(volume) % ubi.LEB == 0, "invalid logical root length")
    require(len(sig) == ROOT_SIGNATURE, "unexpected root signature length")
    require(pack.PAGE < len(boot) < pack.BOOT_SIZE, "boot size")
    require(len(boot) <= layout.parts[layout.boot_index][2], "boot partition overflow")
    require(len(sig) <= layout.parts[layout.sig_index][2], "signature partition overflow")
    layout.capacity(len(volume))

    mtk.check_pair(sig, ubi.payload(volume), b"")
    digest = hashlib.sha256(volume).hexdigest()
    cpio = upgrade.inflate(initramfs, LIMIT)
    require(digest.encode() + b"\0" in cpio, "initramfs does not bind the logical root")

    size = mtk.u32(boot, 8)
    require(0 < size <= len(boot) - pack.PAGE, "invalid kernel length")
    native = upgrade.inflate(boot[pack.PAGE:pack.PAGE + size], LIMIT)
    require(image.validated(boot, dtb) == native, "inconsistent boot payload")
    require(mtk.boot_tree(boot) == dtb, "unexpected boot device tree")
    image.check_kernel(native)
    require(_chosen(dtb) == hashlib.sha256(native).hexdigest(),
            "kernel does not match the chosen identity")
    require(native.count(initramfs) == 1, "kernel does not contain the trusted initramfs")
    return native
