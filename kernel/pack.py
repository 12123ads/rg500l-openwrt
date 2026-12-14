"""Self-built Image -> signed Android boot v2. No device access."""
import gzip
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from rg500l import ROOT, board, firmware, matched, mtk, vendor
from rg500l.rootfs import require

HERE = ROOT / "kernel"
OUT = ROOT / "work/rgkernel"
BOOT = OUT / "boot-verified.img"
VERSION = b"6.18.67-rg500l"


def device_tree(tmp):
    # Same 50 MTDs, including the tail reserved by the existing PMT.
    parts = vendor.partitions(vendor.DATA, None)
    nodes = ['partitions { compatible = "fixed-partitions"; #address-cells = <1>; #size-cells = <1>;']
    for name, (start, size) in parts.items():
        nodes.append(f'partition@{start:x} {{ label = "{name}"; reg = <0x{start:x} 0x{size:x}>; read-only; }};')
    nodes.append("};")
    (tmp / "ab256.dtsi").write_text("\n".join(nodes))
    dtb = tmp / "rg500l.dtb"
    subprocess.run(["dtc", "-q", "-i", tmp, "-i", board.TARGET / "dts", "-I", "dts", "-O", "dtb",
                    "-o", dtb, HERE / "rg500l.dts"], check=True)
    return dtb.read_bytes()


def check_image(image):
    require(image[56:60] == b"ARM\x64" and b"Linux version " + VERSION + b" " in image,
            "unexpected Linux Image")
    off, size, flags = struct.unpack_from("<QQQ", image, 8)
    require(off == 0 and 0 < len(image) <= size <= 0x2800000 and flags & 7 == 2,
            "wrong ARM64 image geometry")
    ik = gzip.decompress(image.split(b"IKCFG_ST", 1)[1].split(b"IKCFG_ED", 1)[0])
    require(ik == (OUT / "linux-6.18.67/.config").read_bytes(), "stale config")
    for option in (b"# CONFIG_MODULES is not set", b"CONFIG_ARCH_MEDIATEK=y",
                   b"CONFIG_COMMON_CLK_MT6890=y", b"CONFIG_MEDIATEK_WATCHDOG=y",
                   b"CONFIG_PSTORE_CONSOLE=y", b"CONFIG_BLK_DEV_INITRD=y"):
        require(option in ik.splitlines(), repr(option))


def verify(boot):
    require(len(boot) < 32 << 20, "A boot partition size")
    (header, data, _), = mtk.segments(boot, "boot")
    require(mtk.u32(header, 12) == 0x40080000 and mtk.u32(header, 32) == 0x42f00000,
            "LK addresses")
    length = mtk.u32(header, 8)
    kernel = data[:length]
    start = mtk.align(length, 2048)
    table = data[start:start + mtk.u32(header, 1648)]
    require(board.boot_id(kernel, table) == header[576:596], "boot ID")
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        require(mtk.boot_tree(boot) == device_tree(Path(tmp)), "wrong board tree")
    image = gzip.decompress(kernel)
    require(image == (OUT / "Image").read_bytes(), "different Image")
    check_image(image)
    return image


def pack():
    os.umask(0o077)
    tool = matched.COMPILED / matched.BOOT_TOOL
    require(firmware.digest(tool) == "e2ea6f2824d6068a823847ec4d6e29178c2d1d6f28028025d611c24945679007",
            "wrong boot image tool")
    check_image((OUT / "Image").read_bytes())
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        temp = Path(folder)
        dtb = device_tree(temp)
        table = bytearray((vendor.DATA / "table.header").read_bytes())
        struct.pack_into(">I", table, 4, 64 + len(dtb))
        struct.pack_into(">I", table, 32, len(dtb))
        (temp / "dt.img").write_bytes(table + dtb)
        subprocess.run([sys.executable, tool, "--meta", matched.PROFILE / "boot-v2.json",
                        "--kernel", OUT / "Image", "--dtb", temp / "dt.img",
                        "--out", temp / "boot.img"], check=True)
        raw = (temp / "boot.img").read_bytes()
        sig = mtk.TestSigner(firmware.KEYS).sign_pair((vendor.DATA / "boot.cert").read_bytes(),
                                                     raw[2048:], raw[:2048])
        boot = raw + sig
        (temp / "Image").write_bytes(verify(boot))
        subprocess.run(["bash", HERE / "qemu.sh", temp / "Image"], check=True)
        candidate = temp / BOOT.name
        candidate.write_bytes(boot)
        candidate.replace(BOOT)
        print("PASS: signed boot, DTB, Image and QEMU", firmware.digest(BOOT))


if __name__ == "__main__":
    pack()
