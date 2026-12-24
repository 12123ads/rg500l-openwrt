"""Reproducible SquashFS -> two-volume AB256 UBI + detached root signature."""
import hashlib
import os
import re
import resource
from pathlib import Path
import struct
import subprocess
import tempfile
from kernel import mtk
from kernel.mtk import require
from . import TOP, WORK, ubi, upgrade

# UBI get_bad_peb_limit() uses the whole 1 GiB master, even for a 256 MiB slot.
# CONFIG_MTD_UBI_BEB_LIMIT=20, no fastmap, zero initial bad blocks.
MASTER_PEBS = (1 << 30) // ubi.PEB
BAD_PEBS = (MASTER_PEBS * 20 + 1023) // 1024
RESERVE_PEBS = BAD_PEBS + 2 + 1 + 1  # volume tables, wear levelling, atomic change
MIN_DATA_PEBS = 128


def _tool(name):
    local = upgrade.HOST / name
    if local.is_file():
        return str(local)
    from shutil import which
    found = which(name)
    require(found, f"{name} is required")
    return found

def entries(fd, paths):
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

def regular_file(entries, name, *, executable=False, minimum=1, maximum=None):
    info = entries.get(name)
    require(info is not None, f"missing {name}")
    mode, size, target = info
    require(mode[0] == "-" and target is None, f"not a regular file: {name}")
    require(size >= minimum, f"empty or short {name}")
    require(maximum is None or size <= maximum, f"oversized {name}")
    require(not executable or mode[3] == "x", f"not executable: {name}")
    return size

def link(entries, name, target):
    info = entries.get(name)
    require(info is not None and info[0][0] == "l" and info[2] == target,
            f"unexpected {name} link")

def read_file(fd, name, limit):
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


def aligned_squash(data):
    require(len(data) >= 96 and data[:4] == b"hsqs", "expected SquashFS")
    size = struct.unpack_from("<Q", data, 40)[0]
    require(96 <= size <= len(data) and not any(data[size:]), "unexpected SquashFS trailer")
    require(struct.unpack_from("<H",data,20)[0] == 4, "expected XZ compression")
    root_bytes = mtk.align(size, ubi.PAGE)
    check_space(root_bytes)
    return data[:size].ljust(root_bytes,b"\0")


def check_space(length):
    require(0 < length <= ubi.ROOT_LIMIT, "invalid root length")
    root_blocks = (length + ubi.LEB - 1)//ubi.LEB
    data_blocks = ubi.ROOT_LIMIT//ubi.PEB - RESERVE_PEBS - root_blocks
    require(data_blocks >= MIN_DATA_PEBS, "insufficient rootfs_data or bad-block reserve")
    return data_blocks


def make_ubi(squash):
    packed = aligned_squash(squash)
    digest = hashlib.sha256(packed).hexdigest()
    tool = WORK/"openwrt/staging_dir/host/bin/ubinize"
    if not tool.is_file():
        tool = TOP/".tools/usr/bin/ubinize"
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        (tmp/"root.sqfs").write_bytes(packed)
        (tmp/"ubi.ini").write_text(f"""[rootfs]
mode=ubi
vol_id=0
vol_type=dynamic
vol_name=rootfs
image=root.sqfs
vol_size={len(packed)}

[rootfs_data]
mode=ubi
vol_id=1
vol_type=dynamic
vol_name=rootfs_data
vol_size={5*ubi.LEB}
vol_flags=autoresize
""")
        subprocess.run([tool if tool.is_file() else "ubinize", "-p", str(ubi.PEB),
                        "-m", str(ubi.PAGE), "-O", str(ubi.PAGE), "-Q", str(int(digest[:8],16)),
                        "-o", "root.ubi", "ubi.ini"],cwd=tmp,check=True)
        raw = (tmp/"root.ubi").read_bytes()
    volume=ubi.root_volume(raw,fresh=True)
    require(volume == packed.ljust(mtk.align(len(packed),ubi.LEB),b"\xff"), "UBI round trip")
    return raw


def verify(ubi_image, signature):
    volume = ubi.root_volume(ubi_image,fresh=True)
    check_space(len(volume))
    mtk.check_pair(signature,ubi.payload(volume),b"")
    return hashlib.sha256(volume).hexdigest()


def signed(squash, *, peer=False):
    raw = make_ubi(squash)
    _, template = ubi.original("b" if peer else "a")
    signer=mtk.TestSigner(TOP/"private/keys")
    sig = signer.sign_pair(template, ubi.payload(ubi.root_volume(raw, fresh=True)), b"")
    return raw, sig, verify(raw,sig)


if __name__ == "__main__":
    # Verify the format against both known-good root signatures, without writing NAND.
    for slot in ("a","b"):
        volume, signature = ubi.original(slot)
        raw = make_ubi(ubi.payload(volume))
        digest = verify(raw,signature)
        require(digest == hashlib.sha256(volume).hexdigest(), "root identity changed")
        print("PASS: reproduced signed read-only volume",slot,len(volume))
