"""Build one-block MT6880 experiments. No device access."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel.mtk import require
from . import HERE, TOP, WORK, disk, image, install, ubi

LAB = WORK / "nfi"
SRC = HERE / "nand"
SIM = WORK / "sim/linux"
PHASES = ("program", "erase")


def pattern():
    out = bytearray()
    for page in range(ubi.PEB//ubi.PAGE):
        x = 0x6890500 + page
        for _ in range(ubi.PAGE):
            x ^= (x << 13) & 0xffffffff
            x ^= x >> 17
            x ^= (x << 5) & 0xffffffff
            out.append(x & 255)
    return bytes(out)


def tree(phase):
    require(phase in PHASES, "unknown NFI phase")
    text = image.BOARD.read_text() + """
&{/chosen} { rg500l,action = "%s"; };
&{/nfi@11005000/nand@0} { rg500l,scratch-test; };
""" % phase
    table = (image.BOARD.parent/"ab256.dtsi").read_text()
    needle = 'partition@13600000 { label = "rootfs_a"; reg = <0x13600000 0x10000000>; read-only; };'
    require(table.count(needle)==1 and table.count("read-only;")==50, "unexpected layout")
    split = needle.replace("0x10000000","0x0ffc0000") + """
    partition@235c0000 { label = "rg_scratch"; reg = <0x235c0000 0x40000>; };"""
    with tempfile.TemporaryDirectory(dir=WORK) as directory:
        src = Path(directory)
        for f in image.BOARD.parent.glob("*.dtsi"):
            shutil.copyfile(f,src/f.name)
        (src/"ab256.dtsi").write_text(table.replace(needle,split))
        (src/"probe.dts").write_text(text)
        dtb = src/"probe.dtb"
        subprocess.run(["dtc","-q","-I","dts","-O","dtb","-o",dtb,src/"probe.dts"],check=True)
        node = "/nfi@11005000/nand@0/partitions"
        nodes = subprocess.check_output(["fdtget","-l",dtb,node],text=True).splitlines()
        require(len(nodes)==51 and nodes[29:32]==["partition@13600000","partition@235c0000",
                                                 "partition@23600000"],"scratch location")
        require(subprocess.check_output(["fdtget","-t","x",dtb,node+"/"+nodes[30],"reg"],
                                        text=True).split()==["235c0000","40000"],"scratch geometry")
        return image.nand_tree(dtb.read_bytes())


def compile_init(folder, sim=False):
    staging = image.TREE/"staging_dir"
    (compiler,) = tuple(staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc"))
    env=dict(os.environ,STAGING_DIR=str(staging),ARCH="arm64",CROSS_COMPILE=str(compiler)[:-3],
             LC_ALL="C",PATH=str(staging/"host/bin")+":"+os.environ["PATH"],
             KBUILD_BUILD_USER="rg500l",KBUILD_BUILD_HOST="nfi-test",KBUILD_BUILD_VERSION="1",
             KBUILD_BUILD_TIMESTAMP="2026-12-14 00:00:00 UTC")
    subprocess.run([compiler,"-std=gnu11","-Wall","-Wextra","-Werror","-Os","-s","-static",
                    *(["-DSIMULATED"] if sim else []),SRC/"probe.c","-o",folder/"init"],env=env,check=True)
    (folder/"init.list").write_text("dir /dev 755 0 0\ndir /proc 755 0 0\ndir /sys 755 0 0\n"
        "nod /dev/console 600 0 0 c 5 1\n"+f"file /init {folder}/init 755 0 0\n")
    return env


def simulate():
    with tempfile.TemporaryDirectory(dir=LAB) as directory:
        folder=Path(directory)
        compile_init(folder,sim=True)
        initrd=folder/"initrd"
        initrd.write_bytes(gzip.compress(subprocess.check_output(
            [SIM/"usr/gen_init_cpio",folder/"init.list"]),mtime=0))
        local=TOP/"work/qemu/usr"
        env=os.environ.copy()
        cmd=["qemu-system-aarch64"]
        if (local/"bin/qemu-system-aarch64").exists():
            env["LD_LIBRARY_PATH"]=str(local/"lib")
            cmd=[local/"bin/qemu-system-aarch64","-L",local/"share/qemu"]
        args="console=ttyAMA0 panic=2 rgtest=nandsim nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
        args+="nandsim.overridesize=10 nandsim.bch=12 nandsim.parts="
        for invalid in (True,False):
            result=subprocess.run(cmd+["-machine","virt,gic-version=3","-cpu","cortex-a55","-m","768",
                "-nodefaults","-nographic","-no-reboot","-monitor","none","-serial","stdio","-nic","none",
                "-kernel",SIM/"arch/arm64/boot/Image","-initrd",initrd,"-append",
                args+("2" if invalid else "1")],env=env,stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60,check=True)
            data=result.stdout
            (LAB/("sim-invalid.log" if invalid else "sim.log")).write_bytes(data)
            if invalid:
                require(b"RG-NFI rejected" in data and b"erasing" not in data,"size check failed")
            else:
                require(b"RG-NFI PASS" in data and b"program verified" in data and b"erase verified" in data,
                        "probe self-test failed, see work/firmware/nfi/sim.log")
        print("PASS: simulated oversize refused, one blank PEB programmed and erased")


def configure_probe(k, init_list):
    # ARM64 lacks CMDLINE_EXTEND. Forcing a command line would discard LK's
    # live bootslot. Expose the initrd guard only in this isolated kernel.
    path = k/"usr/Kconfig"
    text = path.read_text()
    gate = ('config INITRAMFS_FORCE\n'
            '\tbool "Ignore the initramfs passed by the bootloader"\n'
            '\tdepends on CMDLINE_EXTEND || CMDLINE_FORCE\n')
    require(text.count(gate) == 1, "unexpected initramfs Kconfig")
    path.write_text(text.replace(gate, gate.rstrip() + " || ARM64\n"))
    subprocess.run(["scripts/config", "--set-str", "INITRAMFS_SOURCE", init_list,
                    "-e", "INITRAMFS_FORCE", "-e", "WATCHDOG_SYSFS"], cwd=k, check=True)


def build():
    parts = install.candidate(disk.OUTPUT)
    require(len(parts[29])<=ubi.ROOT_LIMIT-ubi.PEB,"root image reaches test block")
    dtbs={phase:tree(phase) for phase in PHASES}
    with tempfile.TemporaryDirectory(dir=LAB) as directory:
        dest=Path(directory)
        env=compile_init(dest)
        k=dest/"linux"
        subprocess.run(["cp","-a","--reflink=auto",disk.KERNEL,k],check=True)
        subprocess.run(["patch","-p1","--batch","--fuzz=0","-i",SRC/"mt6880-pio.patch"],
                       cwd=k,check=True)
        configure_probe(k, dest/"init.list")
        for target in ("olddefconfig","Image"):
            subprocess.run(["make","-j"+os.environ.get("JOBS","8"),target],cwd=k,env=env,check=True)
        raw=(k/"arch/arm64/boot/Image").read_bytes()
        image.check_kernel(raw)
        config=image.image_config(raw)
        require("CONFIG_INITRAMFS_FORCE=y" in config and "CONFIG_CMDLINE_FORCE=y" not in config
                and "CONFIG_WATCHDOG_SYSFS=y" in config and "CONFIG_MTD_PARTITIONED_MASTER=y" not in config
                and "CONFIG_MTD_CMDLINE_PARTS=y" not in config, "unexpected probe config")
        cpio=(k/"usr/initramfs_inc_data").read_bytes()
        require(raw.count(cpio)==1 and (dest/"init").read_bytes() in gzip.decompress(cpio),
                "wrong test init")
        output=dest/"pair"
        output.mkdir()
        (output/"Image").write_bytes(raw)
        for phase,dtb in dtbs.items():
            boot=image.sign(raw,dtb)
            require(image.validated(boot,dtb)==raw,"probe verification failed")
            (output/(phase+".img")).write_bytes(boot)
        key=hashlib.sha256(raw).hexdigest()
        output.rename(LAB/key)
        print("PASS: isolated probe pair",key)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--build",action="store_true",help="also link and sign isolated probe images")
    args=parser.parse_args()
    os.umask(0o077)
    LAB.mkdir(exist_ok=True,parents=True)
    simulate()
    if args.build:
        build()
