"""Create a RAM trial image from the native OpenWrt output. Does not access USB."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from kernel import mtk, pack
from kernel.mtk import require
from . import TOP, WORK
from .check import qemu

TREE = WORK / "openwrt"
OUT = WORK / "ram"
BOOT = OUT / "boot-verified.img"
BOARD = TREE / "target/linux/mediatek/mt6890/dts/rg500l.dts"
LOAD_ADDR = 0x40080000
DT_ADDR = 0x41f00000


def kernel_dir():
    found = list((TREE / "build_dir").glob("target-aarch64*/linux-mediatek_mt6890"))
    require(len(found)==1, "build the native mediatek/mt6890 kernel first")
    return found[0]


def device_tree():
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", BOARD])


USB3_LAB = b"rg500l,usb3-lab"
ADB_LAB = b"rg500l,adb-lab"
FORWARD_LAB = b"rg500l,ppe-forward-lab"
RESTART_LAB = b"rg500l,normal-restart-lab"
SIM_LAB = b"rg500l,sim-eint-lab"
SIM_PROPERTY = b"mediatek,md-eint"


USB_FFS = {"CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_FS=y", "CONFIG_DMA_SHARED_BUFFER=y"}


def check_adb(kernel, tree):
    require(ADB_LAB not in tree and USB_FFS.issubset(image_config(kernel)),
            "expected built-in FunctionFS without the old diagnostic profile")


def check_usb3(kernel, tree, enabled):
    require((USB3_LAB in kernel) == (USB3_LAB in tree) == enabled,
            "RAM USB3 kernel and device tree mismatch")


def nand_tree(tree):
    require(not any(tag in tree for tag in (USB3_LAB, ADB_LAB, SIM_LAB, RESTART_LAB, FORWARD_LAB, b"rg500l,ppe-learn-lab",
                                             b"rg500l,radio-thermal-lab")),
            "RAM trial device tree not allowed on NAND")
    return tree


def image_config(data):
    require(data[56:60] == b"ARM\x64" and b"Linux version 6.18.67" in data,
            "unexpected ARM64 Image")
    offset, size, flags = struct.unpack_from("<QQQ", data, 8)
    require(offset == 0 and 0 < len(data) <= size <= DT_ADDR-LOAD_ADDR and flags & 7 == 2,
            f"ARM64 image size {size} or address overlap")
    _, tag, rest = data.partition(b"IKCFG_ST")
    require(tag and b"IKCFG_ED" in rest, "kernel configuration missing")
    return gzip.decompress(rest.partition(b"IKCFG_ED")[0]).decode().splitlines()


def check_kernel(data, ram=True):
    require(b"rg_med_register_owner" not in data and b"MED stop unconfirmed" not in data,
            "unqualified MED-MCU transport is restricted to isolated builds")
    lines = image_config(data)
    features = """ARM64 RELOCATABLE ARCH_MEDIATEK COMMON_CLK_MT6890 MEDIATEK_WATCHDOG PSTORE_CONSOLE
        MTD_RAW_NAND MTD_NAND_MTK MTD_UBI MTD_UBI_BLOCK YAFFS_FS JFFS2_LZMA
        PINCTRL_MT6880 NET_MEDIATEK_SOC REALTEK_PHY MTK_ECCCI_DRIVER MTK_NET_CCMNI
        USB_MTU3 USB_CONFIGFS_ECM OVERLAY_FS""".split()
    if ram:
        features.extend(("BLK_DEV_INITRD", "VIRTIO_NET", "VIRTIO_MMIO", "SERIAL_AMBA_PL011_CONSOLE"))
    missing = [key for key in features if f"CONFIG_{key}=y" not in lines]
    require(not missing, "missing built-in options: " + ", ".join(missing))
    require(('CONFIG_INITRAMFS_SOURCE=""' not in lines) == ram, "wrong boot mode")


def sign(image, dtb):
    header, data = pack.unsigned(gzip.compress(image, compresslevel=9, mtime=0), dtb)
    signer = mtk.TestSigner(TOP/"private/keys")
    template = (TOP/"private/vendor/boot.cert").read_bytes()
    return header + data + signer.sign_pair(template, data, header)


def validated(boot, dtb):
    require(pack.PAGE < len(boot) < pack.BOOT_SIZE, "boot partition overflow")
    n = mtk.u32(boot, 8)
    require(0 < n < len(boot)-pack.PAGE, "bad compressed length")
    stream = boot[pack.PAGE:pack.PAGE+n]
    header, data = pack.unsigned(stream, dtb)
    end = len(header) + len(data)
    require(boot[:end] == header + data, "invalid LK header, DTB or padding")
    mtk.check_pair(boot[end:], data, header)
    return gzip.decompress(stream)


def verify(boot):
    tree = device_tree()
    image = validated(boot, tree)
    check_usb3(image, tree, USB3_LAB in tree)
    check_adb(image, tree)
    require((SIM_LAB in tree) == (SIM_PROPERTY in image), "wrong SIM metadata profile")
    check_kernel(image)
    require(image == (kernel_dir() / "Image-initramfs").read_bytes(), "stale native Image")
    return image


def publish():
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    image = (kernel_dir() / "Image-initramfs").read_bytes()
    check_kernel(image)
    require((b"mt6890_ppe_xmit" in image) == (os.environ.get("RG_TRIAL_PPE") == "1"),
            "RAM kernel PPE profile mismatch")
    tree = device_tree()
    require((SIM_LAB in tree) == (SIM_PROPERTY in image) ==
            (os.environ.get("RG_TRIAL_SIM_EINT") == "1"), "RAM SIM profile mismatch")
    check_usb3(image, tree, os.environ.get("RG_TRIAL_USB3") == "1")
    from . import adb
    check_adb(image, tree)
    adb.check_initrd(image)
    require((RESTART_LAB in image) == (RESTART_LAB in tree) ==
            (os.environ.get("RG_TRIAL_RESTART") == "1"), "RAM restart profile mismatch")
    probe = b"rg500l,ppe-learn-lab"
    require((probe in tree) == (os.environ.get("RG_TRIAL_PPE_PROBE") == "1") and
            (probe not in tree or probe in image), "RAM PPE diagnostic mismatch")
    radio = b"rg500l,radio-thermal-lab"
    require((radio in image) == (radio in tree) ==
            (os.environ.get("RG_TRIAL_RADIO_THERMAL") == "1"), "RAM radio thermal profile mismatch")
    require((FORWARD_LAB in tree) ==
            (os.environ.get("RG_TRIAL_PPE") == "1" and probe not in tree and radio not in tree),
            "RAM forwarding profile mismatch")
    boot = sign(image, tree)
    with tempfile.TemporaryDirectory(dir=OUT) as stage:
        path = Path(stage)/"Image"
        path.write_bytes(verify(boot))
        qemu(path)
        candidate = Path(stage)/BOOT.name
        candidate.write_bytes(boot)
        candidate.replace(BOOT)
    digest = hashlib.sha256(boot).hexdigest()
    (OUT/"SHA256SUMS").write_text(f"{digest}  {BOOT.name}\n")
    print("PASS: signed RAM trial", len(boot), digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    if parser.parse_args().verify:
        verify(BOOT.read_bytes())
        qemu(kernel_dir()/"Image-initramfs")
    else:
        publish()
