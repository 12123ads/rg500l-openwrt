"""Mount a verified stock AB256 medium on an isolated, cached QEMU NAND."""
import gzip
import os
from pathlib import Path
import subprocess
import tempfile

from kernel.mtk import require
from . import HERE, TOP, WORK, stockmedia, ubi, ubiprobe, upgrade
from .sim.expanded import LINUX


def run(media_path, root_value, *, bad_blocks=0, verify=None):
    media_path = Path(media_path).absolute()
    raw = upgrade.read(media_path, ubi.ROOT_LIMIT)
    options = {} if verify is None else {"verify": verify}
    report = stockmedia.check(raw, root_value, bad_blocks=bad_blocks, **options)
    del raw
    require(bad_blocks == 0, "this mount probe requires a clean simulated NAND")
    kernel = LINUX / "arch/arm64/boot/Image"
    cpio = LINUX / "usr/gen_init_cpio"
    require(kernel.is_file() and cpio.is_file(), "missing cached NAND simulation kernel")
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockmedia-sim-") as name:
        folder = Path(name)
        cc, env = ubiprobe.toolchain()
        program = folder / "check"
        subprocess.run([cc, "-std=gnu11", "-Os", "-static", "-Wall", "-Wextra", "-Werror",
                        f"-DRG_ROOT_LEBS={report.root_lebs}",
                        f"-DRG_DATA_LEBS={report.data_lebs}",
                        f'-DRG_SLOT="{root_value.slot}"',
                        HERE / "stock/media-sim.c", "-o", program],
                       env=env, check=True, timeout=20)
        listing = folder / "init.list"
        listing.write_text("dir /dev 755 0 0\ndir /proc 755 0 0\ndir /sys 755 0 0\n"
                           "nod /dev/console 600 0 0 c 5 1\n"
                           f"file /check {program} 755 0 0\n")
        initrd = folder / "initrd"
        initrd.write_bytes(gzip.compress(subprocess.check_output([cpio, listing]), mtime=0))
        local = TOP / "work/qemu/usr"
        command = ["qemu-system-aarch64"]
        env = os.environ.copy()
        if (local / "bin/qemu-system-aarch64").is_file():
            command = [str(local / "bin/qemu-system-aarch64"), "-L", str(local / "share/qemu")]
            env["LD_LIBRARY_PATH"] = str(local / "lib")
        args = ("console=ttyAMA0 panic=2 rgtest=stockmedia rdinit=/check "
                "nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
                "nandsim.overridesize=12 nandsim.parts=1024 nandsim.bch=12 loglevel=6")
        command += ["-machine", "virt,gic-version=3", "-cpu", "cortex-a55", "-m", "1536",
                    "-nographic", "-no-reboot", "-kernel", str(kernel),
                    "-initrd", str(initrd), "-append", args,
                    "-drive", f"file={media_path},format=raw,if=none,readonly=on,id=flash",
                    "-device", "virtio-blk-device,drive=flash"]
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    log = result.stdout.decode("utf-8", "replace")
    require(result.returncode == 0 and "STOCK-MEDIA STOP" not in log
            and log.count("STOCK-MEDIA root PASS") == 2
            and all(marker in log for marker in
                    ("STOCK-MEDIA BEB=2 PASS", "STOCK-MEDIA BEB=20 PASS", "STOCK-MEDIA PASS")),
            "isolated stock media mount failed:\n" + log[-8000:])
    return log
