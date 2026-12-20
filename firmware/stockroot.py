"""Assemble the isolated 500L 6.18.55 trial root from the fixed SquashFS.

The fixed OTA root is verified by :mod:`firmware.stock618`.  This module works
only on that verified payload in a private staging directory.  Extraction,
retirement and repacking all run inside one ``fakeroot`` session so the original
UID/GID, modes, symlinks and the single ``/dev/console`` node survive.  The
complete original tree is compared before and after retirement, and the packed
SquashFS is extracted again for a second full comparison; only the files named
in ``ALLOWED_REMOVED`` and ``ALLOWED_MODIFIED`` may differ.

A build also writes the A/B slot marker, exactly the two fixed stocktrial
files and one fixed early rc link; no caller-selected symlinks are accepted.
It never writes a device, signs an image, or claims that the result is
flashable on its own.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from kernel import mtk
from kernel.mtk import require
from . import HERE, WORK, stock618, ubi, upgrade
from . import hostfs as full, squash as inputs

ASSETS = HERE / "stock"
PREINIT = Path("lib/preinit/80_mount_root")
SYSUPGRADE = Path("sbin/sysupgrade")
UPGRADED = Path("sbin/upgraded")
DEVICE = Path("dev/console")
SLOT_MARKER = Path("etc/rg500l-stock/slot")
SLOT_MTD = {"a": 29, "b": 42}
REMOVED = {
    Path("etc/rc.d/S99zmtk_boot_done"): ("../init.d/zmtk_boot_done",
                                        Path("etc/init.d/zmtk_boot_done")),
    Path("etc/rc.d/S001restore"): ("../init.d/1restore",
                                   Path("etc/init.d/1restore")),
}
SCRIPTS = {
    Path("etc/init.d/zmtk_boot_done"): (b"ab_image_sync", b"check_bootctrl"),
    Path("etc/init.d/1restore"): (b"/data/sysupgrade.tgz", b"tar -xzf"),
}
ALLOWED_REMOVED = {name.as_posix() for name in REMOVED}
ALLOWED_REMOVED.update(script.as_posix() for _, script in REMOVED.values())
ALLOWED_MODIFIED = {PREINIT.as_posix(), SYSUPGRADE.as_posix(), UPGRADED.as_posix()}
# Fixed by the final stocktrial integration.  No caller may choose paths.
TRIAL_EXTRAS = (Path("usr/libexec/rg-stock-trial"),
               Path("etc/init.d/rg-stock-trial"))
TRIAL_MODES = {TRIAL_EXTRAS[0]: 0o755, TRIAL_EXTRAS[1]: 0o755}
TRIAL_MAGIC = {TRIAL_EXTRAS[0]: b"\x7fELF", TRIAL_EXTRAS[1]: b"#!"}
TRIAL_RC = Path("etc/rc.d/S0000rg-stock-trial")
TRIAL_READY = Path("etc/rc.d/S99zz-rg-stock-ready")
TRIAL_RC_TARGET = "../init.d/rg-stock-trial"
TRIAL_LINKS = (TRIAL_RC, TRIAL_READY)
EXTRA_PROTECTED = {
    DEVICE, PREINIT, SYSUPGRADE, UPGRADED,
    Path("etc/rc.d/S000mount_all"), Path("etc/rc.d/S95done"),
    Path("etc/fstab"), Path("etc/setup_link.sh"),
    Path("sbin/mount_root"), Path("lib/libfstools.so"),
    Path("www/index.html"), SLOT_MARKER, TRIAL_RC, TRIAL_READY,
}
LAYOUT = {
    Path("etc/setup_link.sh"):
        "9884fdb986f7da7f0b6894d6f243f739933db22db8e4f7177a911bee27a564b2",
    Path("etc/fstab"):
        "1c6936d16f2d298bfc7c5a2d9a09e905688381f070356e7912e4e950d209adfd",
    Path("etc/init.d/0mount_all"):
        "229cf67caefa5009f905945b83b4a3e815f673004a77a20c14a05edde0e306b9",
    Path("lib/functions/t750-storage.sh"):
        "31879ee3c177195e762ef2a36362e2766a821fd21cf3dd701232c8f558deebb0",
    Path("sbin/mount_root"):
        "6e821e2252b54eed5b5a816787b97e3389e00417a4e5f22fed00eb1e42d24af3",
    Path("lib/libfstools.so"):
        "3f34b8cf1a52b6800aad89393baa08bb3ddaf9a93ff6ecccd3880b4517a43859",
}
B_BLOCKER = (
    "confirmed slot B still runs abflow.c factory_allowed() and can rewrite "
    "trial A when A's retry count is 4 or more; removing the trial root's S99 "
    "does not change that path, and no verified bound or B-side suppression "
    "exists yet"
)
SOURCE_EPOCH = 1791547265


@dataclass(frozen=True)
class Extra:
    """One stocktrial file admitted by the fixed two-path allowlist.

    ``build(extras=[...])`` must supply exactly the two paths assigned to
    ``TRIAL_EXTRAS``; callers cannot choose paths or add arbitrary overlays.
    """
    path: Path
    data: bytes
    mode: int


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _digest_file(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            result.update(block)
    return result.hexdigest()


def _asset(name):
    return upgrade.read(ASSETS / name, 1 << 20)


def _entry(root, name):
    """Resolve a path below root without following any parent symbolic link."""
    current = root
    parts = Path(name).parts
    require(parts and not Path(name).is_absolute(), f"invalid root path: {name}")
    for index, part in enumerate(parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return None
        if index < len(parts) - 1:
            require(not stat.S_ISLNK(info.st_mode),
                    f"symbolic link in path: {current.relative_to(root)}")
            require(stat.S_ISDIR(info.st_mode),
                    f"expected directory: {current.relative_to(root)}")
    return current


def _directory(root, name):
    path = _entry(root, name)
    require(path is not None, f"missing directory: {name}")
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode),
            f"expected directory: {name}")
    return path


def _file_bytes(path, limit=1 << 20):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            f"unsafe file: {path.name}")
    return upgrade.read(path, limit)


def _file_digest(path, limit=4 << 20):
    return _digest(_file_bytes(path, limit))


def _link(root, name, target):
    path = _entry(root, name)
    require(path is not None, f"missing link: {name}")
    info = path.lstat()
    require(stat.S_ISLNK(info.st_mode), f"not a symbolic link: {name}")
    require(os.readlink(path) == target, f"unexpected link target: {name}")


def _own(path, mode):
    """Give a replacement file the original root ownership and epoch."""
    os.chmod(path, mode)
    try:
        os.chown(path, 0, 0)
    except PermissionError:
        require(not os.environ.get("FAKEROOTKEY"),
                "cannot keep root ownership in the fakeroot session")
    os.utime(path, (SOURCE_EPOCH, SOURCE_EPOCH))


def _extra_path(path):
    path = Path(path)
    require(not path.is_absolute() and path.parts, "extra path must be relative")
    require(".." not in path.parts and "." not in path.parts,
            "unsafe extra path")
    require(path.as_posix() == str(path), "non-canonical extra path")
    require(path not in EXTRA_PROTECTED, f"protected extra path: {path}")
    return path


def _extra_allowlist():
    allowed = []
    for item in TRIAL_EXTRAS:
        path = _extra_path(item)
        require(path not in allowed, f"duplicate trial extra: {path}")
        allowed.append(path)
    require(len(allowed) in (0, 2), "trial extras must be exactly two paths")
    return tuple(allowed)


def _normalize_extras(extras):
    allowed = _extra_allowlist()
    items = list(extras)
    if not items:
        require(not allowed, "configured trial extras are missing")
        return ()
    require(allowed, "trial extra paths are not configured")
    chosen = {}
    for item in items:
        require(isinstance(item, Extra), "extra must be stockroot.Extra")
        path = _extra_path(item.path)
        require(path in allowed, f"extra path is not allowed: {path}")
        require(isinstance(item.data, bytes) and len(item.data) > 0,
                f"empty extra data: {path}")
        require(type(item.mode) is int and 0 <= item.mode <= 0o777,
                f"invalid extra mode: {path}")
        require(item.mode == TRIAL_MODES[path],
                f"unexpected extra mode: {path}")
        require(item.data.startswith(TRIAL_MAGIC[path]),
                f"unexpected extra content type: {path}")
        require(path not in chosen, f"duplicate extra: {path}")
        chosen[path] = Extra(path, item.data, item.mode)
    require(set(chosen) == set(allowed),
            "extras must match exactly the two configured trial paths")
    return tuple(chosen[path] for path in sorted(chosen))


def _install_extras(root, extras):
    for extra in extras:
        require(_entry(root, extra.path) is None,
                f"extra path already exists: {extra.path}")
        if extra.path.parent != Path("."):
            _directory(root, extra.path.parent)
    installed = []
    for extra in extras:
        target = Path(root) / extra.path
        full.put(target, extra.data, extra.mode)
        _own(target, extra.mode)
        info = target.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                f"unsafe extra file: {extra.path}")
        require(stat.S_IMODE(info.st_mode) == extra.mode,
                f"extra mode changed: {extra.path}")
        require(_file_bytes(target) == extra.data,
                f"extra content changed: {extra.path}")
        installed.append(extra)
    return installed


def _check_extras(root, extras):
    checked = []
    for extra in extras:
        path = _entry(root, extra.path)
        require(path is not None, f"missing extra: {extra.path}")
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode),
                f"not a regular extra: {extra.path}")
        require(stat.S_IMODE(info.st_mode) == extra.mode,
                f"unexpected extra mode: {extra.path}")
        require(_file_bytes(path) == extra.data,
                f"unexpected extra content: {extra.path}")
        checked.append({"path": extra.path.as_posix(), "mode": extra.mode,
                        "bytes": len(extra.data), "sha256": _digest(extra.data)})
    return checked


def _slot_extra(slot):
    require(slot in SLOT_MTD, "stock slot must be a or b")
    return Extra(SLOT_MARKER, slot.encode("ascii") + b"\n", 0o644)


def _install_slot(root, slot):
    extra = _slot_extra(slot)
    parent = SLOT_MARKER.parent
    added = []
    current = _entry(root, parent)
    if current is None:
        _directory(root, "etc")
        target = Path(root) / parent
        target.mkdir(mode=0o755)
        _own(target, 0o755)
        added.append(parent.as_posix())
    else:
        require(current.is_dir() and not current.is_symlink(),
                f"unsafe slot directory: {parent}")
    _install_extras(root, (extra,))
    added.append(SLOT_MARKER.as_posix())
    return extra, added


def _install_trial_links(root):
    for name in TRIAL_EXTRAS:
        path = _entry(root, name)
        require(path is not None, f"missing trial extra: {name}")
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o755,
                f"trial extra is not a 0755 file: {name}")
    _directory(root, TRIAL_RC.parent)
    links = []
    for name in TRIAL_LINKS:
        require(_entry(root, name) is None, f"trial rc link already exists: {name}")
        link = Path(root) / name
        os.symlink(TRIAL_RC_TARGET, link)
        try:
            os.lchown(link, 0, 0)
        except PermissionError:
            require(not os.environ.get("FAKEROOTKEY"),
                    f"cannot keep root ownership of {name}")
        require(os.readlink(link) == TRIAL_RC_TARGET,
                f"unexpected trial rc link: {name}")
        links.append(name.as_posix())
    require(TRIAL_RC.name < "S000mount_all", "trial rc link is not early")
    return links


def _check_trial_links(root):
    folder = _directory(root, TRIAL_RC.parent)
    for name in TRIAL_LINKS:
        link = _entry(root, name)
        require(link is not None and link.is_symlink(), f"missing trial rc link: {name}")
        require(os.readlink(link) == TRIAL_RC_TARGET, f"unexpected trial rc target: {name}")
    require(TRIAL_RC.name < "S000mount_all", "trial rc link is not early")
    original = {path.name for path in folder.iterdir()
                if path.name.startswith("S") and path.name not in
                {link.name for link in TRIAL_LINKS}}
    require(original, "no original S rc entries")
    require(TRIAL_READY.name > max(original), "ready link is not after original S entries")
    names = {path.name for path in folder.iterdir() if "rg-stock" in path.name}
    require(names == {link.name for link in TRIAL_LINKS}, "unexpected trial rc entry")
    for name in TRIAL_EXTRAS:
        path = _entry(root, name)
        require(path is not None and path.is_file() and not path.is_symlink(),
                f"missing trial extra: {name}")
        require(stat.S_IMODE(path.lstat().st_mode) == 0o755,
                f"trial extra is not 0755: {name}")
    return {"links": [{"path": name.as_posix(), "target": TRIAL_RC_TARGET}
                      for name in TRIAL_LINKS],
            "early": TRIAL_RC.name, "late": TRIAL_READY.name,
            "before": "S000mount_all", "after_all_original_s": max(original)}


def _check_slot(root, slot):
    require(slot in SLOT_MTD, "stock slot must be a or b")
    _directory(root, SLOT_MARKER.parent)
    path = _entry(root, SLOT_MARKER)
    require(path is not None, "missing stock slot marker")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode),
            "unsafe stock slot marker")
    require(stat.S_IMODE(info.st_mode) == 0o644,
            "unexpected stock slot marker mode")
    expected = slot.encode("ascii") + b"\n"
    require(_file_bytes(path, 16) == expected, "stock slot marker mismatch")
    return {"slot": slot, "mtd": SLOT_MTD[slot], "path": SLOT_MARKER.as_posix(),
            "sha256": _digest(expected)}


def _write_extras(stage, extras):
    if not extras:
        return None
    records = []
    for index, extra in enumerate(extras):
        name = f"extra-{index}"
        path = Path(stage) / name
        path.write_bytes(extra.data)
        os.chmod(path, 0o600)
        records.append({"path": extra.path.as_posix(), "file": name,
                        "mode": extra.mode})
    spec = Path(stage) / "extras.json"
    spec.write_text(json.dumps(records), encoding="utf-8")
    return spec


def _load_extras(stage, spec):
    if spec in (None, "-"):
        return _normalize_extras(())
    records = json.loads(Path(spec).read_text(encoding="utf-8"))
    require(isinstance(records, list), "invalid extras specification")
    items = []
    for record in records:
        require(isinstance(record, dict) and set(record) == {"path", "file", "mode"},
                "invalid extras record")
        path = Path(stage) / record["file"]
        require(path.is_file() and not path.is_symlink(), "missing extra payload")
        items.append(Extra(Path(record["path"]), path.read_bytes(), record["mode"]))
    return _normalize_extras(items)


def read_source(source=None, *, release=None, package=None):
    """Return verified 109504088-byte SquashFS bytes and the stock618 release."""
    if release is not None:
        require(isinstance(release, stock618.Release), "invalid stock618 release")
    if source is None and release is None:
        release = stock618.inspect(stock618.OTA if package is None else Path(package))
    if source is None:
        require(release is not None, "missing stock root input")
        data = release.image
    elif isinstance(source, stock618.Release):
        release = source
        data = source.image
    elif isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        path = Path(source)
        require(path.is_absolute() and path.parent.is_dir(),
                "source path must be absolute")
        with upgrade.regular(path, stock618.ROOT_BYTES_USED) as stream:
            data = stream.read(stock618.ROOT_BYTES_USED + 1)
    require(len(data) == stock618.ROOT_BYTES_USED, "unexpected stock SquashFS size")
    require(_digest(data) == stock618.ROOT_IMAGE_SHA256, "unexpected stock SquashFS digest")
    require(data[:4] == b"hsqs", "not a SquashFS image")
    if release is not None:
        require(release.bytes_used == stock618.ROOT_BYTES_USED,
                "unexpected stock618 bytes_used")
        require(_digest(release.squash) == stock618.ROOT_PAYLOAD_SHA256,
                "unexpected stock618 payload")
    return data, release


def _stocktrial_extras():
    """Build exactly the two fixed Extras through the stocktrial module."""
    from . import stocktrial
    files = stocktrial.files()
    require(isinstance(files, dict), "stocktrial.files() must return a mapping")
    expected = {path.as_posix() for path in TRIAL_EXTRAS}
    require(set(files) == expected, "stocktrial files do not match fixed extras")
    extras = []
    for path in TRIAL_EXTRAS:
        value = files[path.as_posix()]
        require(isinstance(value, tuple) and len(value) == 2,
                f"invalid stocktrial file: {path}")
        data, mode = value
        extras.append(Extra(path, data, mode))
    return tuple(extras)


def retire(root):
    """Remove only the trial gates and upgrade protection, before changing."""
    root = upgrade.directory(Path(root))
    preinit = _asset("preinit-mount-root")
    sysupgrade = _asset("sysupgrade")
    upgraded = _asset("upgraded")
    actions = []

    remove_links = []
    for name, (target, _) in REMOVED.items():
        path = _entry(root, name)
        if path is None:
            continue
        info = path.lstat()
        require(stat.S_ISLNK(info.st_mode), f"unexpected object: {name}")
        require(os.readlink(path) == target, f"unexpected link target: {name}")
        remove_links.append(path)

    remove_files = []
    for name, markers in SCRIPTS.items():
        path = _entry(root, name)
        if path is None:
            continue
        data = _file_bytes(path)
        for marker in markers:
            require(marker in data, f"unexpected content: {name}")
        remove_files.append(path)

    preinit_path = _entry(root, PREINIT)
    require(preinit_path is not None, f"missing {PREINIT}")
    current = _file_bytes(preinit_path)
    if current != preinit:
        for marker in (b"mount_root start", b"boot_run_hook preinit_mount_root",
                       b"/sysupgrade.tgz", b"/tmp/sysupgrade.tar", b"tar xzf"):
            require(marker in current, f"unexpected {PREINIT}")
        actions.append(f"replace {PREINIT} without config restore")

    sysupgrade_path = _entry(root, SYSUPGRADE)
    require(sysupgrade_path is not None, f"missing {SYSUPGRADE}")
    current = _file_bytes(sysupgrade_path)
    if current != sysupgrade:
        require(b"include /lib/upgrade" in current or
                b"platform_check_image" in current,
                f"unexpected {SYSUPGRADE}")
        actions.append(f"replace {SYSUPGRADE} with a fail-closed stub")

    upgraded_path = _entry(root, UPGRADED)
    require(upgraded_path is not None, f"missing {UPGRADED}")
    current = _file_bytes(upgraded_path)
    if current != upgraded:
        require(b"sysupgrade" in current and b"/lib/upgrade/stage2" in current,
                f"unexpected {UPGRADED}")
        actions.append(f"replace {UPGRADED} with a fail-closed stub")

    for path in remove_links:
        path.unlink()
        actions.append(f"remove {path.relative_to(root)}")
    for path in remove_files:
        path.unlink()
        actions.append(f"remove {path.relative_to(root)}")
    if _file_bytes(preinit_path) != preinit:
        full.put(preinit_path, preinit, 0o644)
        _own(preinit_path, 0o644)
    if _file_bytes(sysupgrade_path) != sysupgrade:
        full.put(sysupgrade_path, sysupgrade, 0o755)
        _own(sysupgrade_path, 0o755)
    if _file_bytes(upgraded_path) != upgraded:
        full.put(upgraded_path, upgraded, 0o755)
        _own(upgraded_path, 0o755)
    return actions


def _manifest(root):
    """Full path/type/mode/UID/GID/content/link/device manifest of a tree."""
    root = Path(root)
    result = {}

    def scan(folder, prefix):
        for entry in os.scandir(folder):
            info = entry.stat(follow_symlinks=False)
            name = prefix + entry.name
            mode = stat.S_IMODE(info.st_mode)
            if stat.S_ISDIR(info.st_mode):
                result[name] = ("d", mode, info.st_uid, info.st_gid, None)
                scan(entry.path, name + "/")
            elif stat.S_ISREG(info.st_mode):
                result[name] = ("f", mode, info.st_uid, info.st_gid,
                                (info.st_size, _digest_file(Path(entry.path))))
            elif stat.S_ISLNK(info.st_mode):
                result[name] = ("l", mode, info.st_uid, info.st_gid,
                                os.readlink(entry.path))
            elif stat.S_ISCHR(info.st_mode):
                result[name] = ("c", mode, info.st_uid, info.st_gid,
                                (os.major(info.st_rdev), os.minor(info.st_rdev)))
            elif stat.S_ISBLK(info.st_mode):
                result[name] = ("b", mode, info.st_uid, info.st_gid,
                                (os.major(info.st_rdev), os.minor(info.st_rdev)))
            else:
                raise ValueError(f"unsupported tree object: {name}")

    scan(root, "")
    return result


def _compare(before, after, removed, modified, added=()):
    names = set(before)
    remaining = set(after)
    allowed_added = set(added)
    require(remaining - names == allowed_added,
            f"unexpected new paths: {sorted((remaining - names) - allowed_added)[:4]}")
    missing = names - remaining
    require(missing == set(removed),
            f"unexpected removed paths: {sorted(missing - set(removed))[:4]}")
    for name in sorted(names & remaining):
        if name in modified:
            continue
        require(before[name] == after[name], f"unexpected change: {name}")


def _unsquash(image, tree):
    require(not tree.exists(), f"staging path already exists: {tree.name}")
    result = subprocess.run(
        [inputs._tool("unsquashfs4"), "-processors", "4", "-strict-errors",
         "-no-progress", "-d", str(tree), str(image)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    require(result.returncode == 0, "cannot extract the SquashFS")
    require(tree.is_dir() and not tree.is_symlink(), "missing extracted root")
    console = _entry(tree, DEVICE)
    require(console is not None and stat.S_ISCHR(console.lstat().st_mode),
            "extraction did not preserve /dev/console; run under fakeroot")
    for probe in ("usr/bin/ccci_mdinit", "usr/bin/ql_datacall",
                  "lib/modules/6.18.55", "etc/openwrt_release",
                  "lib/apk/db/installed", "www/index.html"):
        require(_entry(tree, probe) is not None, f"extracted root lacks {probe}")
    return tree


def _pack(tree, image):
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(SOURCE_EPOCH))
    subprocess.run(
        [inputs._tool("mksquashfs4"), str(tree), str(image), "-noappend",
         "-comp", "xz", "-Xpreset", "9", "-Xe", "-Xlc", "0", "-Xlp", "2",
         "-Xpb", "2", "-b", "262144", "-no-xattrs", "-processors", "4",
         "-no-progress"],
        cwd=tree.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=1200, check=True)
    require(image.is_file() and image.stat().st_size > 0, "missing packed SquashFS")


def _verify_image(image, extras=(), slot=None):
    with image.open("rb") as stream:
        fd = stream.fileno()
        paths = ["sbin/sysupgrade", "sbin/upgraded", "www/index.html",
                 "etc/rc.d/S000mount_all", "etc/rc.d/S99zmtk_boot_done",
                 "etc/rc.d/S001restore", "etc/init.d/zmtk_boot_done",
                 "etc/init.d/1restore", *(extra.path.as_posix() for extra in extras)]
        if slot is not None:
            paths.append(SLOT_MARKER.as_posix())
        if extras:
            paths.extend(link.as_posix() for link in TRIAL_LINKS)
        entries = inputs._entries(fd, paths)
        for name in ("sbin/sysupgrade", "sbin/upgraded"):
            inputs._file(entries, name, executable=True)
            require(inputs._read(fd, name, 4096) == _asset(Path(name).name),
                    f"packed {name} differs from the stub")
        inputs._file(entries, "www/index.html")
        require(_digest(inputs._read(fd, "www/index.html", 8192)) ==
                stock618.NATIVE_INDEX_SHA256, "packed homepage changed")
        inputs._link(entries, "etc/rc.d/S000mount_all", "../init.d/0mount_all")
        for name in ("etc/rc.d/S99zmtk_boot_done", "etc/rc.d/S001restore",
                     "etc/init.d/zmtk_boot_done", "etc/init.d/1restore"):
            require(name not in entries, f"packed root still has {name}")
        for extra in extras:
            name = extra.path.as_posix()
            inputs._file(entries, name)
            require(entries[name][0] == stat.filemode(stat.S_IFREG | extra.mode),
                    f"packed extra mode differs: {name}")
            require(inputs._read(fd, name, len(extra.data) + 1) == extra.data,
                    f"packed extra content differs: {name}")
        if slot is not None:
            name = SLOT_MARKER.as_posix()
            inputs._file(entries, name)
            require(entries[name][0] == stat.filemode(stat.S_IFREG | 0o644),
                    "packed slot marker mode differs")
            require(inputs._read(fd, name, 16) == slot.encode("ascii") + b"\n",
                    "packed slot marker differs")
        if extras:
            for link in TRIAL_LINKS:
                inputs._link(entries, link.as_posix(), TRIAL_RC_TARGET)


def _check_preinit_attach(root):
    folder = _directory(root, "lib/preinit")
    hooks = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name):
        if path.name >= "80_mount_root":
            break
        require(path.is_file() and not path.is_symlink(), f"unexpected hook: {path.name}")
        data = _file_bytes(path)
        for marker in (b"ubiattach", b"ubimkvol", b"ubiformat", b"ubiblock",
                       b"mount_root start", b"ubi.mtd="):
            require(marker not in data,
                    f"preinit hook attaches storage before mount_root: {path.name}")
        hooks.append(path.name)
    preinit = _file_bytes(_entry(root, "etc/preinit"))
    for marker in (b"ubiattach", b"ubimkvol", b"ubiformat", b"ubiblock",
                   b"mount_root start", b"ubi.mtd="):
        require(marker not in preinit, "preinit entry attaches storage")
    require(b"boot_run_hook preinit_main" in preinit, "preinit entry does not run main")
    return hooks


def _check_layout(root):
    for name, digest in LAYOUT.items():
        path = _entry(root, name)
        require(path is not None, f"missing {name}")
        require(_file_digest(path) == digest, f"unexpected {name}")

    setup = _file_bytes(_entry(root, "etc/setup_link.sh"))
    for marker in (b"ln -s /dev/mtd27 /dev/mtd/boot_a",
                   b"ln -s /dev/mtd29 /dev/mtd/rootfs_a",
                   b"ln -s /dev/mtd40 /dev/mtd/boot_b",
                   b"ln -s /dev/mtd42 /dev/mtd/rootfs_b",
                   b"ln -s /dev/mtd48 /dev/mtd/user_data",
                   b"bootslot=", b"${basename}_${active_slot}"):
        require(marker in setup, f"missing MTD alias: {marker.decode()}")

    fstab = _file_bytes(_entry(root, "etc/fstab"))
    require(b"/dev/block/nvcfg" in fstab and b"/dev/block/user_data" not in fstab,
            "unexpected vendor fstab")
    active = [line for line in fstab.splitlines()
              if line.strip() and not line.lstrip().startswith(b"#")]
    require(not any(b"rootfs_data" in line or b"/data" in line or
                    b"/overlay" in line or b"user_data" in line
                    for line in active), "fstab can mount the shared overlay")

    mount_all = _file_bytes(_entry(root, "etc/init.d/0mount_all"))
    for marker in (b"START=00", b"/etc/setup_link.sh",
                   b"t750_mount_nand_userdata", b"mount -a",
                   b"t750_modem_storage_ready"):
        require(marker in mount_all, f"missing mount_all step: {marker.decode()}")
    require(b"rootfs_data" not in mount_all, "mount_all touches the overlay volume")

    storage = _file_bytes(_entry(root, "lib/functions/t750-storage.sh"))
    for marker in (b"/dev/mtd/user_data", b't750_ubi_find_volume "$ubi" data',
                   b't750_ubi_find_volume "$ubi" user_data',
                   b"t750_mount_nand_userdata"):
        require(marker in storage, f"missing user_data guard: {marker.decode()}")
    require(b"rootfs_data" not in storage, "storage helper selects rootfs_data")


def _check_fstools(root):
    mount_root = _file_bytes(_entry(root, "sbin/mount_root"))
    for marker in (b"fstools_overlay_name", b"rootfs_data",
                   b"overlay selector %s unavailable, trying rootfs_data"):
        require(marker in mount_root, "fstools mount_root lacks overlay selector")
    fstools = _file_bytes(_entry(root, "lib/libfstools.so"))
    for marker in (b"/sys/class/ubi", b"ubi%*u_%u", b"/dev/ubiblock%u_%u",
                   b"data_bytes", b"Couldn't read %s/name"):
        require(marker in fstools, "libfstools lacks UBI name enumeration")
    return {
        "mount_root": "sbin/mount_root",
        "overlay_name": "rootfs_data",
        "volume_match": "exact sysfs volume name (ubi_volume_find)",
        "volume_match_source": "libfstools.so disassembly",
        "residual": "a volume literally named rootfs_data on any preinit-attached "
                    "UBI device would still match; media must rule that out",
        "media_verified": False,
        "ubiblock_skipped": True,
    }


def _check_preserved(root):
    for name, target in (("etc/rc.d/S000mount_all", "../init.d/0mount_all"),
                         ("etc/rc.d/S95done", "../init.d/done")):
        _link(root, name, target)
    done = _file_bytes(_entry(root, "etc/init.d/done"))
    require(b"mount_root done" in done, "missing mount_root done call")

    release_data = _file_bytes(_entry(root, "etc/openwrt_release"))
    fields = {}
    for line in release_data.decode("ascii").splitlines():
        match = re.fullmatch(r"DISTRIB_([A-Z0-9_]+)='([^']*)'", line)
        require(match is not None and match.group(1) not in fields,
                "unexpected openwrt_release")
        fields[match.group(1)] = match.group(2)
    require(all(fields.get(name) == value
                for name, value in stock618.RELEASE_FIELDS.items()),
            "unexpected openwrt_release fields")
    require(_file_bytes(_entry(root, "etc/openwrt_version"), 128) ==
            b"t750-main-port5-e4974473dbae\n", "unexpected openwrt_version")

    modules = _directory(root, "lib/modules/6.18.55")
    built = [path for path in modules.iterdir()
             if path.is_file() and path.name.endswith(".ko")]
    require(len(built) == stock618.MODULE_COUNT, "missing 6.18.55 kernel modules")

    installed = _file_bytes(_entry(root, "lib/apk/db/installed"), 4 << 20).decode(
        "utf-8", "surrogateescape")
    packages = re.findall(r"^P:(\S+)$", installed, re.M)
    require(len(packages) == stock618.PACKAGE_COUNT and
            len(set(packages)) == stock618.PACKAGE_COUNT,
            "unexpected package records")
    require(all(name in packages for name in stock618.COMPONENT_PACKAGES),
            "missing package component record")
    for files in stock618.COMPONENT_FILES.values():
        for name in files:
            path = _entry(root, name)
            require(path is not None and path.is_file(), f"missing vendor file: {name}")
    _directory(root, "www/luci-static/resources/view/modem")

    index = _file_bytes(_entry(root, "www/index.html"), 8192)
    require(_digest(index) == stock618.NATIVE_INDEX_SHA256,
            "unexpected native LuCI homepage")
    require(_entry(root, "usr/share/ucode/luci/template/rg500l/panel.ut") is None,
            "legacy panel template present")
    require(_entry(root, "www/luci-static/resources/rg500l-panel") is None,
            "legacy panel resources present")


def _check_removed(root):
    for name, (_, script) in REMOVED.items():
        require(_entry(root, name) is None, f"removed link still present: {name}")
        require(_entry(root, script) is None, f"removed script still present: {script}")
    for name in SCRIPTS:
        require(_entry(root, name) is None, f"removed script still present: {name}")

    for name in (SYSUPGRADE, UPGRADED):
        path = _entry(root, name)
        require(path is not None, f"missing {name}")
        require(_file_bytes(path) == _asset(name.name), f"{name} is not the stub")
        require(stat.S_IMODE(path.lstat().st_mode) == 0o755,
                f"{name} stub is not executable")

    preinit = _file_bytes(_entry(root, PREINIT))
    require(preinit == _asset("preinit-mount-root"), "unpatched preinit mount root")
    for forbidden in (b"/sysupgrade.tgz", b"/tmp/sysupgrade.tar", b"tar xzf",
                      b"missing_lines"):
        require(forbidden not in preinit, "preinit still restores configuration")

    for name in ("etc/init.d", "etc/hotplug.d", "etc/rc.d"):
        folder = _entry(root, name)
        if folder is None:
            continue
        require(folder.is_dir() and not folder.is_symlink(), f"unexpected {name}")
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            data = _file_bytes(path, 1 << 20)
            require(b"ab_image_sync" not in data,
                    f"remaining peer clone caller: {path.relative_to(root)}")
            require(b"/data/sysupgrade.tgz" not in data,
                    f"remaining shared config import: {path.relative_to(root)}")


def _check_upgrade_paths(root):
    flash = _entry(root, "www/luci-static/resources/view/system/flash.js")
    require(flash is not None and flash.is_file(), "missing LuCI flash page")
    require(b"/sbin/sysupgrade" in _file_bytes(flash, 1 << 20),
            "LuCI flash page no longer uses the guarded entry")
    for name in ("etc/init.d", "etc/hotplug.d", "etc/rc.d", "lib/preinit"):
        folder = _entry(root, name)
        if folder is None:
            continue
        require(folder.is_dir() and not folder.is_symlink(), f"unexpected {name}")
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            data = _file_bytes(path, 1 << 20)
            require(b"/sbin/upgraded" not in data and b"/lib/upgrade/stage2" not in data,
                    f"remaining upgrade exec caller: {path.relative_to(root)}")
    return {
        "luci": "www/luci-static/resources/view/system/flash.js -> sbin/sysupgrade stub",
        "procd_ubus": "system.sysupgrade -> sbin/upgraded stub",
        "stage2_reachable": False,
    }


def _boot_selector(release):
    if release is None:
        return None
    dtb = mtk.boot_tree(release.boot)
    values = re.findall(rb"fstools_overlay_name=([^ \t\0]+)", dtb)
    require(len(values) <= 1, "duplicate fstools overlay selector")
    selector = values[0].decode() if values else "rootfs_data"
    require(selector == "rootfs_data", "unexpected fstools overlay selector")
    attachments = re.findall(rb"ubi\.mtd=([0-9]+)", dtb)
    require(len(attachments) <= 1, "multiple UBI attachments in bootargs")
    return selector


def check_tree(root, *, selector=None, slot=None, extras=()):
    """Validate a retired tree and report only root-side overlay evidence."""
    root = upgrade.directory(Path(root))
    extras = tuple(extras)
    if extras:
        extras = _normalize_extras(extras)
    require(selector in (None, "rootfs_data"), "unsafe fstools overlay selector")
    slot_report = _check_slot(root, slot) if slot is not None else None
    _check_layout(root)
    _check_preserved(root)
    _check_removed(root)
    hooks = _check_preinit_attach(root)
    fstools = _check_fstools(root)
    fstools["selector"] = selector or "not supplied"
    fstools["pre_mount_root_hooks"] = hooks
    fstools["pre_mount_root_storage_attach"] = False
    upgrades = _check_upgrade_paths(root)
    extra_report = _check_extras(root, extras)
    trial_report = _check_trial_links(root) if extras else None
    return {
        "status": "offline-root",
        "flashable": False,
        "root": {
            "homepage_sha256": stock618.NATIVE_INDEX_SHA256,
            "modules": stock618.MODULE_COUNT,
            "packages": stock618.PACKAGE_COUNT,
            "release": "t750-main-port5-e4974473dbae",
        },
        "fstools": fstools,
        "upgrade": upgrades,
        "extras": extra_report,
        "trial": trial_report,
        "slot": slot_report,
        "blockers": [B_BLOCKER],
    }


def _assemble(stage, source, image, selector, slot, extras_spec):
    require(os.environ.get("FAKEROOTKEY"), "assembly must run under fakeroot")
    stage = Path(stage)
    source = Path(source)
    image = Path(image)
    data, _ = read_source(source)
    require(slot in SLOT_MTD, "stock slot must be a or b")
    extras = _load_extras(stage, extras_spec)
    tree = stage / "tree"
    _unsquash(source, tree)
    before = _manifest(tree)
    actions = retire(tree)
    _, slot_added = _install_slot(tree, slot)
    _install_extras(tree, extras)
    if extras:
        _install_trial_links(tree)
    after = _manifest(tree)
    added = set(slot_added)
    added.update(extra.path.as_posix() for extra in extras)
    if extras:
        added.update(link.as_posix() for link in TRIAL_LINKS)
    _compare(before, after, ALLOWED_REMOVED, ALLOWED_MODIFIED, added)
    report = check_tree(tree, selector=selector, slot=slot, extras=extras)
    _pack(tree, image)
    verify = stage / "verify"
    _unsquash(image, verify)
    _compare(after, _manifest(verify), set(), set())
    _verify_image(image, extras, slot)
    report["actions"] = actions
    (stage / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _check_output(output):
    output = Path(output)
    require(output.is_absolute() and output.parent.is_dir(),
            "output path must be absolute")
    require(not os.path.lexists(output), f"output already exists: {output.name}")
    return output


def _copy_new(image, output):
    output = _check_output(output)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        with os.fdopen(fd, "wb") as target, image.open("rb") as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return output


def build(output, *, source=None, release=None, package=None, slot="a", extras=()):
    """Build an offline trial SquashFS.  The result is never marked flashable.

    ``slot`` is ``a`` or ``b`` and writes ``/etc/rg500l-stock/slot``.  ``extras``
    may contain only :class:`Extra` values at the fixed ``TRIAL_EXTRAS`` paths.
    """
    output = _check_output(output)
    require(slot in SLOT_MTD, "stock slot must be a or b")
    extras = _normalize_extras(extras)
    data, release = read_source(source, release=release, package=package)
    selector = _boot_selector(release)
    stage = Path(tempfile.mkdtemp(prefix="stockroot-", dir=WORK))
    try:
        source_path = stage / "source.sqfs"
        source_path.write_bytes(data)
        os.chmod(source_path, 0o600)
        image = stage / "candidate.squashfs"
        spec = _write_extras(stage, extras)
        env = dict(os.environ, PYTHONPATH=str(HERE.parent),
                   SOURCE_DATE_EPOCH=str(SOURCE_EPOCH))
        result = subprocess.run(
            ["fakeroot", "--", sys.executable, "-B", "-m", "firmware.stockroot",
             "_assemble", str(stage), str(source_path), str(image),
             selector or "-", slot, str(spec) if spec is not None else "-"],
            cwd=HERE.parent, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=1200)
        require(result.returncode == 0,
                "assembly failed: " + result.stderr.decode("utf-8", "replace")[-800:])
        report = json.loads((stage / "report.json").read_text(encoding="utf-8"))
        report["source"] = {
            "squashfs_sha256": stock618.ROOT_IMAGE_SHA256,
            "bytes_used": stock618.ROOT_BYTES_USED,
        }
        if release is not None:
            report["source"].update({
                "ota_sha256": stock618.OTA_SHA256,
                "boot_sha256": _digest(release.boot),
            })
        output = _copy_new(image, output)
        size = output.stat().st_size
        lebs = (size + ubi.LEB - 1) // ubi.LEB
        report["output"] = {
            "path": str(output),
            "bytes": size,
            "sha256": _digest_file(output),
            "lebs": lebs,
        }
        return report
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser(
        "build", help="assemble the offline trial root and stocktrial extras",
        description="Assemble an offline SquashFS from the fixed OTA and the "
                    "current stocktrial.files() outputs. Does not sign or flash.")
    command.add_argument("output", type=Path)
    command.add_argument("--package", type=Path)
    command.add_argument("--slot", choices=("a", "b"), default="a")

    command = commands.add_parser(
        "retire", help="patch an already-unpacked tree in place; no assembly or pack",
        description="Patch an already-unpacked tree in place. This is not a "
                    "candidate build and does not add the slot marker, trial "
                    "extras or fixed rc link.")
    command.add_argument("tree", type=Path)

    command = commands.add_parser(
        "check", help="check an already-unpacked retired tree; not a build or flashable claim",
        description="Check an already-unpacked retired tree. This is a focused "
                    "tree audit, not a candidate build and not a flashability claim.")
    command.add_argument("tree", type=Path)

    command = commands.add_parser("_assemble", help=argparse.SUPPRESS)
    command.add_argument("stage", type=Path)
    command.add_argument("source", type=Path)
    command.add_argument("image", type=Path)
    command.add_argument("selector")
    command.add_argument("slot")
    command.add_argument("extras")

    arguments = parser.parse_args(argv)
    if arguments.command == "retire":
        print(json.dumps({"actions": retire(arguments.tree)}, indent=2,
                         sort_keys=True))
    elif arguments.command == "check":
        print(json.dumps(check_tree(arguments.tree), indent=2, sort_keys=True))
    elif arguments.command == "_assemble":
        selector = None if arguments.selector == "-" else arguments.selector
        _assemble(arguments.stage, arguments.source, arguments.image, selector,
                  arguments.slot, arguments.extras)
    else:
        print(json.dumps(build(arguments.output, package=arguments.package,
                               slot=arguments.slot,
                               extras=_stocktrial_extras()),
                         indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
