"""Compile one private fixture and boot it without NICs, storage or USB passthrough."""
import gzip
import os
import shutil
import subprocess

from firmware import HERE, TOP, ubiprobe
from kernel.mtk import require


def run_fixture(d, linux, source, board=None):
    require(source in ("ppe.c", "med.c"), "unsupported virtual kernel fixture")
    cc, env = ubiprobe.toolchain()
    shutil.copyfile(HERE / "sim" / source, d / "probe.c")
    (d / "Makefile").write_text("obj-m := probe.o\n")
    subprocess.run(["make", "-s", "-C", linux, "M="+str(d), "modules"], env=env,
                   check=True, timeout=60)
    subprocess.run([cc, "-Os", "-Wall", "-Werror", "-static", HERE / "sim/spmi-init.c",
                    '-DRG_FIXTURE="/probe.ko"', "-o", d / "init"], env=env, check=True, timeout=20)
    (d / "list").write_text("dir /dev 755 0 0\nnod /dev/console 600 0 0 c 5 1\n"
                            f"file /init {d}/init 755 0 0\nfile /probe.ko {d}/probe.ko 400 0 0\n")
    data = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", d / "list"])
    (d / "rd").write_bytes(gzip.compress(data, mtime=0))
    local = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = os.environ.copy()
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
            "-monitor", "none", "-serial", "stdio", "-cpu", "cortex-a55", "-m", "768",
            "-kernel", linux / "arch/arm64/boot/Image", "-initrd", d / "rd",
            "-append", "console=ttyAMA0 panic=1 loglevel=6", "-machine", "virt,gic-version=3"]
    if board:
        base = d / "base.dtb"
        dump = [*cmd[:-1], cmd[-1] + ",dumpdtb=" + str(base)]
        subprocess.run(dump, env=env, check=True, stdin=subprocess.DEVNULL, timeout=15)
        cmd.extend(["-dtb", board(d, base)])
    out = subprocess.check_output(cmd, env=env, stdin=subprocess.DEVNULL,
                                  stderr=subprocess.STDOUT, timeout=45).decode(errors="replace")
    return out
