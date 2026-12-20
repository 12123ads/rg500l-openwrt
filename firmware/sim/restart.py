"""Run the signed RAM userland with a memory-backed syscon in QEMU virt."""
import argparse
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from firmware import HERE, TOP, WORK, adb, fullimage, image, ramcheck, ubiprobe, upgrade
from kernel import pack
from kernel.mtk import require

SRC = HERE / "sim"
NODE = "/watchdog@10007000/reboot-mode"
CASES = {"download": ("download", 9, 1), "normal": ("-", 0, 0), "stale": ("-", 9, 0),
         "other": ("-", 2, 0)}


def properties(path):
    def get(prop, kind):
        return subprocess.check_output(["fdtget", "-t", kind, path, NODE, prop],
                                       timeout=10, text=True).strip()

    require(get("compatible", "s") == "syscon-reboot-mode", "wrong driver")
    names = subprocess.check_output(["fdtget", "-p", path, NODE], text=True).splitlines()
    props = {k: int(get(k, "u")) for k in names if k.startswith("mode-") or k in ("mask", "offset")}
    require(props.get("offset") == 0x24 and props.get("mask") == 15 and
            props.get("mode-download") == 9 and "mode-normal" not in props and
            all(re.fullmatch(r"[a-z-]+", k) for k in props), "recheck mode semantics")
    return props


def board(d, props, initial, fixed):
    config = "".join(f"{key} = <{value}>;" for key, value in props.items())
    source = f"""/dts-v1/; /plugin/;
&{{/}} {{
    #address-cells = <2>; #size-cells = <2>;
    {'chosen { rg500l,normal-restart-lab; };' if fixed else ''}
    watchdog@10007000 {{
        compatible = "rg500l,ram-regmap";
        reg = <0 0x10007000 0 0x1000>;
        rg500l,simulation;
        rg500l,initial = <{initial}>;
        reboot-mode {{ compatible = "syscon-reboot-mode"; {config} }};
    }};
}};
"""
    subprocess.run(["dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", d/"mode.dtbo", "-"],
                   input=source, text=True, check=True)
    subprocess.run(["fdtoverlay", "-i", d/"base", "-o", d/"guest", d/"mode.dtbo"], check=True)
    require(properties(d/"guest") == props, "mode properties changed")


def check(case, log, fixed=False):
    cmd, mode, writes = CASES[case]
    cleared = fixed and case == "stale"
    if cleared:
        mode, writes = 0, 1
    verb = "reboot_download" if case == "download" else "reboot"
    expected = f"RG-RESTART event=1 command={cmd} value={0xa5a5b6c0 | mode:08x} writes={writes}"
    require(log.count("RG-REQUEST ") == 1 and "RG-REQUEST " + verb + "\n" in log and
            log.count("RG-RESTART ") == 1 and expected + "\n" in log and
            "Restarting system" in log and
            log.index("RG-REQUEST ") < log.index(expected) < log.index("Restarting system") and
            log.count("RG-NORMAL cleared download request") == int(cleared) and
            "RG-NORMAL unverified" not in log and
            not any(v in log for v in ("RG-RESTART-STOP", "Kernel panic", "Power down", "Oops:")),
            "unexpected shutdown: " + log[-1000:])
    print("PASS", case, expected, flush=True)


def run(d, linux, boot, pin, *, fixed=False):
    raw = upgrade.read(boot, pack.BOOT_SIZE)
    require(fullimage.sha(raw) == pin, "wrong RAM receipt")
    tree = ramcheck.canonical_tree("restart" if fixed else "cellular")
    kernel = image.validated(raw, tree)
    image.check_kernel(kernel)
    archive_members = ramcheck.archive(kernel)
    require((image.RESTART_LAB in kernel) == fixed, "wrong restart driver")
    if fixed:
        # Use the exact signed kernel, adding only the memory-backed test
        # platform module and check script via a separate QEMU initrd.
        require((linux/".config").read_text().splitlines() == image.image_config(kernel),
                "need the corresponding RAM build for the module")
        (d/"Image").write_bytes(kernel)
        archive = b""
    else:
        archive = archive_members
    members = adb.members(archive_members, (ramcheck.TIMER, ramcheck.TRIAL, "sbin/procd", "etc/rg500l/model"))
    require(members.get(ramcheck.TRIAL) == b"RAM\n" and "etc/rg500l/model" not in members and
            members.get(ramcheck.TIMER) == (HERE/"files"/ramcheck.TIMER).read_bytes() and
            b"reboot_download" in members["sbin/procd"], "not the RAM trial")
    (d/"source").write_bytes(tree)
    props = properties(d/"source")
    shutil.copyfile(SRC/"restart.c", d/"rg-restart.c")
    (d/"Makefile").write_text("obj-m := rg-restart.o\n")
    _, env = ubiprobe.toolchain()
    subprocess.run(["make", "-s", "-C", linux, "M="+str(d), "modules"], env=env, check=True, timeout=90)
    (d/"list").write_text(f"file /rg-restart.ko {d}/rg-restart.ko 400 0 0\n"
                          f"file /etc/rc.d/S99zz-restart {SRC}/restart-check 755 0 0\n")
    extra = subprocess.check_output([linux/"usr/gen_init_cpio", "-t", "0", d/"list"])
    (d/"rd").write_bytes(gzip.compress(archive + bytes(-len(archive) % 4) + extra, mtime=0))
    local = TOP/"work/qemu/usr"
    env = os.environ.copy()
    cmd = ["qemu-system-aarch64"]
    if (local/"bin/qemu-system-aarch64").is_file():
        cmd = [local/"bin/qemu-system-aarch64", "-L", local/"share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local/"lib")
    cmd += ["-no-user-config", "-nodefaults", "-nographic", "-no-reboot", "-monitor", "none",
            "-serial", "stdio", "-cpu", "cortex-a55", "-smp", "4", "-m", "1024", "-nic", "none",
            "-kernel", d/"Image" if fixed else linux/"arch/arm64/boot/Image", "-initrd", d/"rd", "-machine"]
    machine = "virt,gic-version=3"
    subprocess.run([*cmd, machine+",dumpdtb="+str(d/"base")], env=env, stdin=subprocess.DEVNULL,
                   check=True, timeout=15)
    for case in CASES:
        if case == "other" and not fixed:
            continue
        board(d, props, {"stale": 9, "other": 2}.get(case, 0), fixed)
        args = "console=ttyAMA0 panic=1 rgtest=qemu rgcase=" + ("download" if case=="download" else "normal")
        with (d/case).open("wb") as log:
            subprocess.run([*cmd, machine, "-dtb", d/"guest", "-append", args], env=env, cwd=d,
                           stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=100)
        check(case, (d/case).read_text(errors="replace"), fixed)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("boot", type=Path)
    parser.add_argument("pin")
    parser.add_argument("linux", type=Path)
    parser.add_argument("--restart-trial", action="store_true", help="use signed restart kernel and matching build tree")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        run(Path(tmp), opts.linux.absolute(), opts.boot.absolute(), opts.pin, fixed=opts.restart_trial)
