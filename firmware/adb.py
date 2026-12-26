"""Provision the factory USB daemon from this unit's signed AB256 A snapshot."""
import gzip
import hashlib
import stat

from kernel.mtk import require
from . import HERE, image, ubi, upgrade
from . import root

# Identical to the 013424 factory binaries. Keep the old UCI ABI private to
# adbd_usb and use the firmware's musl loader, libc and libgcc.
DAEMON = "sbin/adbd_usb"
INIT = "etc/init.d/rg-usb"
GADGET = "usr/libexec/rg-adb"
FACTORY = {
    DAEMON: (DAEMON, "74fb03267e876a2883a8522634c7f2bd3fe60d70f4910da9b61c04020a7919da"),
    "usr/lib/rg-adb/libuci.so": ("lib/libuci.so", "6915256fb934f196ace5aa1031f00b831cc7c3d331e11d9c64e6174f52e08a04"),
    "usr/lib/rg-adb/libubox.so.20230523": ("lib/libubox.so.20230523", "af4254f3b8612ae137f6fa9bece95930a8897b81bd2124052fa7453854093750"),
}
SCRIPTS = {INIT: HERE / "files" / INIT, GADGET: HERE / "adb/gadget.sh"}
# Same service switch as the working AB256 B. The old A config leaves
# the transport offline even after successful FunctionFS enumeration.
USB = "etc/config/usb"
USB_CONFIG = b"config usb 'adb'\n\toption service_adb_enable '1'\n"
PATHS = (*FACTORY, *SCRIPTS, USB)
INITRD_EXEC = ("init", "bin/busybox", "lib/libc.so", DAEMON, *SCRIPTS)
OBSOLETE = ("usr/libexec/rg-adbd", "etc/uci-defaults/99-rg-adb")


def _verify(paths, read, *, current_scripts):
    require(all(path in paths for path in PATHS) and not any(path in paths for path in OBSOLETE),
            "missing factory USB files or stale diagnostic service")
    require(read(USB) == USB_CONFIG, "ADB service disabled or USB settings changed")
    for path, (_, pin) in FACTORY.items():
        require(hashlib.sha256(read(path)).hexdigest() == pin, f"wrong USB input: {path}")
    if current_scripts:
        for path, src in SCRIPTS.items():
            require(read(path) == src.read_bytes(), f"stale USB script: {path}")


def verify(files):
    _verify(files, files.__getitem__, current_scripts=True)


def stage(tree):
    volume, _ = ubi.original("a")
    with upgrade.memory(volume) as fd:
        files = {path: root.read_file(fd, src, 1 << 20) for path, (src, _) in FACTORY.items()}
    files[USB] = USB_CONFIG
    files.update((path, src.read_bytes()) for path, src in SCRIPTS.items())
    verify(files)
    # The overlay copies directory modes too. Never propagate a private
    # build umask to paths traversed by unprivileged services such as ubusd.
    tree.mkdir(mode=0o700, parents=True, exist_ok=True)
    for parent in ("sbin", "usr", "usr/lib", "usr/lib/rg-adb", "usr/libexec",
                   "etc", "etc/init.d", "etc/config"):
        folder = tree / parent
        require(folder.resolve() == folder, "unsafe USB staging directory")
        folder.mkdir(exist_ok=True)
        folder.chmod(0o755)
    for path, data in files.items():
        upgrade.put(tree / path, data, 0o755 if path == DAEMON or path in SCRIPTS else 0o644)


def check_root(fd, *, current_scripts=True):
    link = "etc/rc.d/S13rg-usb"
    index = root.entries(fd, (*PATHS, *OBSOLETE, link))
    root.link(index, link, "../init.d/rg-usb")
    for path in PATHS:
        root.regular_file(index, path, executable=path == DAEMON or path in SCRIPTS, maximum=1 << 20)
    _verify(index, lambda path: root.read_file(fd, path, 1 << 20), current_scripts=current_scripts)


def check_initrd(kernel):
    rd = upgrade.read(image.kernel_dir() / "linux-6.18.67/usr/initramfs_inc_data", 32 << 20)
    require(kernel.count(rd) == 1, "wrong linked RAM userland")
    verify(members(gzip.decompress(rd), (*PATHS, *OBSOLETE)))


def members(raw, wanted, *, links=None):
    """Read only selected regular members. Never extract the archive onto disk."""
    pos = 0
    found = {}
    links = links or {}
    checked_links = set()
    paths = {p.encode() for p in (*wanted, *links)}
    while True:
        hdr = raw[pos:pos + 110]
        require(len(hdr) == 110 and hdr.startswith(b"070701"), "invalid initramfs")
        mode, uid, gid, nlink = (int(hdr[n:n+8], 16) for n in (14, 22, 30, 38))
        length, size = int(hdr[54:62], 16), int(hdr[94:102], 16)
        name = raw[pos + 110:pos + 110 + size]
        require(name.endswith(b"\0") and name.count(0) == 1, "bad initramfs name")
        start = (pos + 110 + size + 3) & ~3
        pos = (start + length + 3) & ~3
        require(pos <= len(raw), "short initramfs entry")
        name = name[:-1].removeprefix(b"./").removeprefix(b"/")
        if name == b"TRAILER!!!":
            require(not length and not any(raw[pos:]), "unexpected additional archive")
            break
        if name in paths:
            path = name.decode("ascii")
            if path in links:
                require(path not in checked_links and stat.S_ISLNK(mode) and not uid and not gid and
                        nlink == 1 and raw[start:start+length].removesuffix(b"\0") == links[path], "wrong initramfs link: " + path)
                checked_links.add(path)
                continue
            require(path not in found and stat.S_ISREG(mode) and not uid and not gid and
                    nlink == 1 and not mode & 0o022 and
                    (path not in INITRD_EXEC or mode & 0o100),
                    "unsafe initramfs member " + path)
            found[path] = raw[start:start+length]
    require(checked_links == links.keys(), "missing initramfs loader link")
    return found


def clear():
    tree = image.TREE / "files"
    for rel in (*FACTORY, GADGET, USB, *OBSOLETE):
        path = tree / rel
        require(path.resolve() == path, "unexpected debug staging link")
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--clear", action="store_true")
    if parser.parse_args().clear:
        clear()
    else:
        stage(image.TREE / "files")
