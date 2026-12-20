"""Make a root-verified, read-only installation candidate using the native kernel."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel import mtk
from kernel.mtk import require
from . import HERE, WORK, TOP, image, root, ubi, check

TREE=image.TREE
OUTPUT=WORK/"install"
KERNEL=WORK/"installed-kernel"


def compile_kernel(volume, rootfs):
    kdir=image.kernel_dir()
    native=kdir/"linux-6.18.67"
    data = (native / "arch/arm64/boot/Image").read_bytes()
    require(image.USB_FFS.issubset(image.image_config(data)), "missing development USB support")
    require(image.RESTART_LAB not in data, "RAM-only normal restart kernel")
    require(image.SIM_PROPERTY not in data, "RAM-only SIM metadata build")
    require(image.USB3_LAB not in data, "RAM-only USB3 build cannot supply the NAND kernel")
    require(b"mt6890_ppe_xmit" not in data,
            "RAM-only PPE build cannot supply the NAND kernel")
    require(b"rg500l,radio-thermal-lab" not in data,
            "RAM-only radio thermal build cannot supply the NAND kernel")
    (compiler,)=tuple((TREE/"staging_dir").glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc"))
    digest=hashlib.sha256(volume).hexdigest()
    user=TREE/"staging_dir/target-aarch64_cortex-a53_musl/usr"
    home=WORK/"early"
    home.mkdir(exist_ok=True)
    subprocess.run([compiler,"-std=gnu11","-Os","-Wall","-Wextra","-Werror","-static","-s",
                    f'-DROOT_DIGEST="{digest}"',f"-DROOT_BYTES={len(volume)}",
                    "-I",user/"include", HERE/"early.c","-L",user/"lib",
                    "-lmbedcrypto","-o",home/"init"],check=True)
    lines=[f"dir /{d} 755 0 0" for d in ("dev","proc","sys","rom","ram","new","bin","lib")]
    lines+=["nod /dev/console 600 0 0 c 5 1",f"file /init {home}/init 755 0 0",
            "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
    lines+=[f"file /{n} {rootfs}/{n} 755 0 0" for n in ("bin/busybox","lib/libc.so","lib/libgcc_s.so.1")]
    (home/"init.list").write_text("\n".join(lines)+"\n")
    # Isolate this private second link from OpenWrt's RAM build and module stamps.
    sources=[native/".config.set",*sorted((TREE/"target/linux/mediatek/mt6890").rglob("*"))]
    manifest=hashlib.sha256()
    for f in sources:
        if f.is_file():
            manifest.update(f.relative_to(TREE).as_posix().encode()+b"\0"+hashlib.sha256(f.read_bytes()).digest())
    stamp=KERNEL/".rg-board"
    if not stamp.exists() or stamp.read_text() != manifest.hexdigest():
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            temp=Path(tmp)
            subprocess.run(["cp","-a","--reflink=auto",native,temp/"linux"],check=True)
            if KERNEL.exists():
                require(KERNEL.is_dir() and not KERNEL.is_symlink() and stamp.is_file(),
                        "unexpected installed-kernel directory")
                KERNEL.rename(temp/"previous")
            (temp/"linux").rename(KERNEL)
            stamp.write_text(manifest.hexdigest())
    shutil.copyfile(native/".config",KERNEL/".config")
    subprocess.run(["scripts/config","--set-str","INITRAMFS_SOURCE",home/"init.list",
                    "-e","INITRAMFS_COMPRESSION_GZIP","-d","INITRAMFS_COMPRESSION_NONE",
                    "-e","BLK_DEV_INITRD","-e","RD_GZIP","-e","INITRAMFS_FORCE",
                    "--set-val","INITRAMFS_ROOT_UID",str(os.getuid()),
                    "--set-val","INITRAMFS_ROOT_GID",str(os.getgid())],cwd=KERNEL,check=True)
    env=dict(os.environ,ARCH="arm64",CROSS_COMPILE=str(compiler)[:-3],LC_ALL="C",
             PATH=str(TREE/"staging_dir/host/bin")+":"+os.environ["PATH"],
             KBUILD_BUILD_USER="rg500l",KBUILD_BUILD_HOST="openwrt",
             KBUILD_BUILD_VERSION="1",KBUILD_BUILD_TIMESTAMP="2026-12-14 00:00:00 UTC")
    for target in ("olddefconfig","Image"):
        subprocess.run(["make","-j"+os.environ.get("JOBS","12"),target],cwd=KERNEL,env=env,check=True)
    result=(KERNEL/"arch/arm64/boot/Image").read_bytes()
    image.check_kernel(result)
    require("CONFIG_SQUASHFS_XZ=y" in image.image_config(result), "missing built-in XZ")
    return result


def check_rejections(kernel, volume):
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        path = Path(folder)/"bad-volume"
        check.qemu(kernel,reject="missing")
        path.write_bytes(volume[:-ubi.PAGE])
        check.qemu(kernel,volume=path,reject="short")
        damaged = bytearray(volume)
        damaged[ubi.PAGE] ^= 1
        path.write_bytes(damaged)
        check.qemu(kernel,volume=path,reject="corrupt")


def build():
    os.umask(0o077)
    os.environ["STAGING_DIR"]=str(TREE/"staging_dir")
    path=image.kernel_dir()/"root.squashfs"
    raw,sig,digest=root.signed(path.read_bytes())
    volume=ubi.root_volume(raw,fresh=True)
    rootfs=image.kernel_dir().parent/"root-mediatek"
    require((rootfs/"opt/rg500l/vendor/usr/bin/ql_datacall").is_file(),"cellular root required")
    require((rootfs/"etc/rg500l-trial").is_file(),"trial guard missing")
    kernel=compile_kernel(volume,rootfs)
    tree=image.nand_tree(image.device_tree())
    boot=image.sign(kernel,tree)
    require(image.validated(boot,tree)==kernel,"early kernel mismatch")
    require(root.verify(raw,sig)==digest,"rootfs volume mismatch")
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        tmp=Path(folder)
        (tmp/"volume").write_bytes(volume)
        (tmp/"Image").write_bytes(kernel)
        check.qemu(tmp/"Image",volume=tmp/"volume")
        check_rejections(tmp/"Image",volume)
        entries={"boot-verified.img":boot, "root_ro.sig":sig, "rootfs.ubi":raw}
        sums=""
        for name,data in entries.items():
            (tmp/name).write_bytes(data)
            sums+=f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        (tmp/"SHA256SUMS").write_text(sums)
        for name in (*entries,"SHA256SUMS"):
            (tmp/name).replace(OUTPUT/name)
    print("PASS: root-verified candidate with RAM overlay",digest)


if __name__ == "__main__":
    build()

