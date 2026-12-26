"""Inspect the signed boot tree and its embedded early userspace archive."""
import hashlib
import re
import subprocess
import zlib

from kernel.mtk import require


def check_release_tree(tree, key, volume, slot, *, serial, batch, preinit):
    """Check signed slot bindings without the current build's board template."""
    from . import abrelease, image, mtdpolicy, upgrade, ubi

    require(len(volume) % ubi.LEB == 0 and 24 <= len(volume) // ubi.LEB <= 32,
            "invalid signed root size")
    resident = image.release_tree_mode(tree, serial=serial, slot=slot)
    expected = {"action": "ab-" + slot, "kernel-sha256": key,
                "root-sha256": hashlib.sha256(volume).hexdigest(),
                "root-lebs": str(len(volume) // ubi.LEB),
                "data-lebs": str(940 - len(volume) // ubi.LEB),
                "release": abrelease.marker(serial, batch, slot).decode(), "preinit-sha256": preinit}
    with upgrade.memory(tree) as fd:
        def get(*args):
            return subprocess.check_output(["fdtget", upgrade.proc(fd), *args], pass_fds=(fd,)).split()

        parts = mtdpolicy.release_policy(slot, serial=serial)
        nodes = get("-l", image.PARTITIONS_PATH)
        require(nodes == [f"partition@{start:x}".encode() for _, start, _, _ in parts],
                "unexpected signed partition order")
        paths = [image.PARTITIONS_PATH + "/" + node.decode() for node in nodes]
        for prop, values in (("label", [name.encode() for name, *_ in parts]),
                             ("reg", [str(n).encode() for _, start, size, _ in parts for n in (start, size)])):
            require(get("-t", "s" if prop == "label" else "u",
                        *(arg for path in paths for arg in (path, prop))) == values,
                    "changed signed partition " + prop)
        for path, (_, _, _, writable) in zip(paths, parts, strict=True):
            properties = get("-p", path)
            require(set(properties) == ({b"label", b"reg"} if writable else {b"label", b"reg", b"read-only"}) and
                    len(properties) == (2 if writable else 3) and
                    (writable or not get("-t", "bx", path, "read-only")), "changed signed partition permissions")
        for name, value in expected.items():
            raw = subprocess.check_output(["fdtget", "-t", "bx", upgrade.proc(fd),
                                           "/chosen", "rg500l," + name], pass_fds=(fd,))
            require(bytes(int(v, 16) for v in raw.split()) == value.encode() + b"\0",
                    "wrong signed slot binding: " + name)
    return resident


def release_ramdisk(kernel):
    """Find the unique bounded gzip/newc archive in an authenticated Image."""
    from . import adb

    found = []
    for match in re.finditer(b"\x1f\x8b\x08", kernel):
        start = match.start()
        stream = zlib.decompressobj(31)
        try:
            raw = stream.decompress(memoryview(kernel)[start:], (32 << 20) + 1)
        except zlib.error:
            continue
        if not raw.startswith(b"070701"):
            continue
        require(stream.eof and len(raw) <= 32 << 20, "invalid embedded initramfs gzip")
        files = adb.members(raw, ("init", "resident-preinit"))
        require(files.keys() == {"init", "resident-preinit"}, "incomplete embedded initramfs")
        end = len(kernel) - len(stream.unused_data)
        found.append(kernel[start:end])
    require(len(found) == 1, "expected one embedded release initramfs")
    return found[0]
