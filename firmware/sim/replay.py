"""Reboot four separate QEMU guests using a local signed A candidate. No USB."""
import gzip
import os
from pathlib import Path
import subprocess
import tempfile

from kernel.mtk import require
from firmware import HERE, TOP, WORK, disk, image, install, ubi

SIM = WORK / "sim"
SIZE = ubi.ROOT_LIMIT


def run():
    os.umask(0o077)
    parts = install.candidate(disk.OUTPUT)
    raw = parts[29]
    volume = ubi.root_volume(raw, fresh=True)
    require(len(raw) <= SIZE, "candidate too large for simulated device")
    kernel = SIM / "linux"
    staging = image.TREE / "staging_dir"
    (gcc,) = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(os.environ, STAGING_DIR=str(staging))
    qemu = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    if (qemu / "bin/qemu-system-aarch64").exists():
        env["LD_LIBRARY_PATH"] = str(qemu / "lib")
        cmd = [qemu / "bin/qemu-system-aarch64", "-L", qemu / "share/qemu"]
    with tempfile.TemporaryDirectory(dir=SIM) as tmp:
        folder = Path(tmp)
        subprocess.run([gcc, "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                        HERE / "sim/replay.c", "-o", folder / "init"], check=True, env=env)
        listing = folder / "init.list"
        listing.write_text("".join(f"dir /{name} 755 0 0\n" for name in
                                   ("dev", "proc", "sys", "base", "data", "merged")) +
                           "nod /dev/console 600 0 0 c 5 1\n" +
                           f"file /init {folder}/init 755 0 0\n")
        initrd = folder / "initrd"
        initrd.write_bytes(gzip.compress(subprocess.check_output(
            [kernel / "usr/gen_init_cpio", listing]), mtime=0))
        state = folder / "state"
        state.write_bytes(raw.ljust(SIZE, b"\xff") + volume)
        for step in range(1, 5):
            args = ("console=ttyAMA0 panic=2 nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
                    f"nandsim.overridesize=10 nandsim.bch=12 rgtest=replay{step}")
            path = SIM / f"replay-{step}.log"
            with path.open("wb") as log:
                subprocess.run(cmd + ["-machine", "virt,gic-version=3", "-cpu", "cortex-a55",
                    "-m", "768", "-nodefaults", "-nographic", "-no-reboot", "-nic", "none",
                    "-monitor", "none", "-serial", "stdio", "-kernel", kernel / "arch/arm64/boot/Image",
                    "-initrd", initrd, "-drive", "file=state,format=raw,if=none,id=flash",
                    "-device", "virtio-blk-device,drive=flash", "-append", args],
                    cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT, check=True, timeout=150)
            output = path.read_bytes()
            require(f"RG-REPLAY {step} verified".encode() in output and b"RG-NAND PASS" in output
                    and b"RG-NAND FAIL" not in output and b"Kernel panic" not in output,
                    f"replay failed, see {path}")
            if step in (2, 3):
                require(b"UBIFS (ubi0:1): recovery completed" in output,
                        f"UBIFS did not replay its journal, see {path}")
            with state.open("rb") as stream:
                stream.seek(SIZE)
                require(stream.read() == volume, "logical reference changed")
            print("PASS: simulated boot", step, flush=True)


if __name__ == "__main__":
    run()
