"""Replace static ubinize tables with Linux UBI atomic copies, offline."""
import gzip
import os
from pathlib import Path
import re
import subprocess
import tempfile

from firmware import HERE, TOP, WORK, persistcheck as pc, ubi, ubiprobe
from kernel.mtk import require

LINUX = WORK / "sim/linux"
APPEND = ("console=ttyAMA0 panic=2 rgtest=expand rdinit=/fullinit "
          "nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
          "nandsim.overridesize=12 nandsim.parts=1024,4,128 nandsim.bch=12 loglevel=7")


def _source(image, volume, blocks=24):
    first = blocks + 2
    require(24 <= blocks <= 32 and len(volume) == blocks * ubi.LEB
            and len(image) % ubi.PEB == 0 and first * ubi.PEB < len(image) <= 941 * ubi.PEB,
            "expected compact preinitialized image")
    ubi.payload(volume)
    seq = None
    for n in range(len(image) // ubi.PEB):
        peb = memoryview(image)[n * ubi.PEB:(n + 1) * ubi.PEB]
        current = pc._ec_header(peb, n)
        if seq is None:
            seq = current
        require(current == seq and seq, "mixed or missing image sequence")
        vid = peb[ubi.PAGE:ubi.PAGE + 64]
        body = peb[2 * ubi.PAGE:]
        identity = pc._vid_header(vid, body, n, installed=True)
        expected = (ubi.LAYOUT, n) if n < 2 else (0, n - 2) if n < first else (1, n - first)
        require(not vid[6] and identity == (*expected, 0), "unexpected source mapping")
        if n == 0:
            table = body
            for i in range(pc.TABLE_RECORDS):
                pc._table_record(i, table[i * pc.RECORD:(i + 1) * pc.RECORD])
            require(int.from_bytes(table[:4], "big") == blocks and
                    int.from_bytes(table[pc.RECORD:pc.RECORD + 4], "big") == 940 - blocks and
                    table[pc.TABLE_USED:] == memoryview(pc.ERASED_BODY)[pc.TABLE_USED:],
                    "invalid static layout")
        elif n == 1:
            require(body == table, "static tables disagree")
        elif n < first:
            start = (n - 2) * ubi.LEB
            require(body == memoryview(volume)[start:start + ubi.LEB], "signed root mismatch")


def _run(folder, disk, blocks=24):
    cc, env = ubiprobe.toolchain()
    init = folder / "fullinit"
    subprocess.run([cc, "-std=gnu11", "-Os", "-static", "-Wall", "-Wextra", "-Werror",
                    f"-DRG_ROOT_LEBS={blocks}", HERE / "sim/fullinit.c", "-o", init],
                   env=env, check=True)
    listing = folder / "init.list"
    listing.write_text("dir /dev 755 0 0\ndir /proc 755 0 0\ndir /sys 755 0 0\n"
                       "nod /dev/console 600 0 0 c 5 1\n"
                       f"file /fullinit {init} 755 0 0 /init\n")
    rd = folder / "initrd"
    rd.write_bytes(gzip.compress(subprocess.check_output(
        [LINUX / "usr/gen_init_cpio", listing]), mtime=0))
    local = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = os.environ.copy()
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd.extend(["-machine", "virt,gic-version=3", "-cpu", "cortex-a55", "-m", "1536",
                "-nodefaults", "-nographic", "-no-reboot", "-monitor", "none",
                "-serial", "stdio", "-nic", "none", "-initrd", rd,
                "-kernel", LINUX / "arch/arm64/boot/Image", "-append", APPEND,
                "-drive", f"file={disk},format=raw,if=none,id=flash",
                "-device", "virtio-blk-device,drive=flash"])
    result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=120)
    stop = re.search(rb"RG-EXPAND media STOP line [0-9]+", result.stdout)
    require(result.returncode == 0 and b"RG-EXPAND saved" in result.stdout and not stop,
            stop.group().decode() if stop else "isolated UBI resize failed")


def prepare(image: bytes, volume: bytes) -> bytes:
    """Use only a newly built seed and its independently verified signed root."""
    return _prepare(image, volume, 24)


def prepare_release(image: bytes, volume: bytes) -> bytes:
    return _prepare(image, volume, len(volume) // ubi.LEB)


def _prepare(image, volume, blocks):
    _source(image, volume, blocks)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        folder = Path(tmp)
        disk = folder / "flash"
        with disk.open("xb") as stream:
            stream.write(image)
            for _ in range(len(image) // ubi.PEB, pc.TOTAL_PEBS):
                stream.write(pc.ERASED_PEB)
            stream.write(volume)
        _run(folder, disk, blocks)
        with disk.open("rb") as stream:
            pc.verify_stream(stream, volume, expanded=True)
            stream.seek(0)
            tables = stream.read(2 * ubi.PEB)
        previous = 0
        for n in range(2):
            start = n * ubi.PEB + ubi.PAGE
            vid = tables[start:start + 64]
            seq = int.from_bytes(vid[40:48], "big")
            require(vid[6] == 1 and int.from_bytes(vid[12:16], "big") == n
                    and int.from_bytes(vid[20:24], "big") == pc.TABLE_IO
                    and seq > previous, "missing atomic layout copy")
            previous = seq
        # Keep every non-layout PEB byte-for-byte, including UBIFS metadata.
        return tables + memoryview(image)[2 * ubi.PEB:]
