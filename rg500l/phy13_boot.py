"""Rebuild the OCPU boot image with RG500L-EU PHY wiring and address mapping."""
import gzip
import hashlib
import re
from pathlib import Path
import struct
import subprocess
import tempfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from . import board, mtk
from . import firmware as fw
from .rootfs import checked, require

BOOT_DUMP = "3b7ff2dab7cb826c70e8b985393a35311b82f3762445c7a005054d2560c7b1da"
DTS = board.TARGET / "dts/mt6890-rg500l-phy13.dts"


def match_serdes(kernel, reference):
    # mt6890-eth SoC data, located via the compatible's R_AARCH64_RELATIVE
    # relocation. mtk_mac_config tests bytes 39/40 for MAC0/1 respectively.
    soc = 0x110fa28
    ref_soc = 0x109fff8
    require(kernel[soc:soc+40] == reference[ref_soc:ref_soc+40]
            and kernel[soc+39:soc+41] == b"\x01\x00"
            and reference[ref_soc+39:ref_soc+41] == b"\x01\x01"
            and mtk.u32(kernel, 0x8ea590) == 0x3940a000
            and mtk.u32(kernel, 0x8ea598) == 0x39409c00,
            "unexpected MT6890 MAC speed flags")
    kernel[soc+40] = reference[ref_soc+40]

    # The built-in Realtek driver binds before Quectel's. Match the latter's
    # rate adaptation (option 2, fixed 2500BASE-X toward the MAC). Option 0
    # follows copper speed, leaving a 1G partner talking to a 2.5G MAC.
    # Only change the SGMII case of rtl8221b_config_init on this board.
    require(struct.unpack_from("<2I", kernel, 0x599098) == (0x7100101f, 0x540009c0)
            and struct.unpack_from("<3I", kernel, 0x5990c8) ==
            (0x2a1403e4, 0x528007e3, 0x528d2f42)  # MMD 30, reg 0x697a
            and struct.unpack_from("<2I", kernel, 0x5991d4) == (0x52800014, 0x17ffffb7),
            "unexpected RTL8221B SerDes setup")
    struct.pack_into("<I", kernel, 0x5991d4, 0x52800054)  # mov w20, #2


def kernel_image(ocpu, backup):
    # Both directions of the vendor's MAC <-> MDIO address translation.
    kernel = bytearray(gzip.decompress(ocpu))
    require(mtk.sha(kernel).hex() == "38f368c7dae94276d653c7914703d13bb6ca7d0803ff243651fbba0bea1b1deb",
            "unsupported OCPU kernel")
    reference = gzip.decompress(backup[2048:2048 + mtk.u32(backup, 8)])
    for pos, src, old, new in ((0x47687c, 0x482690, 0x71007c1f, 0x71000c1f),
                               (0x47689c, 0x4826b0, 0x528003e0, 0x52800060)):
        require(mtk.u32(kernel, pos) == old and mtk.u32(reference, src) == new,
                "unexpected PHY mapping instruction")
        kernel[pos:pos+4] = reference[src:src+4]
    require(kernel[0x47687c:0x4768b4] == reference[0x482690:0x4826c8], "PHY mapping mismatch")

    # Both vendor builds read eth->base + 0xc5000808 (outside the 0x20000
    # MAC window), then OR flags into the result and write to offset 0x10000.
    # Read the same register we write. Retain the Backup board's enable mask.
    sequence = (0x52810101, 0xaa1603e0, 0x72b8a001, 0x97fff114, 0x52a00022,
                0x5283e021, 0x2a010001, 0xaa1603e0, 0x97fff109)
    require(struct.unpack_from("<9I", kernel, 0x47bb68) == sequence and
            struct.unpack_from("<9I", reference, 0x4879d4) ==
            (*sequence[:5], 0x52806021, *sequence[6:]), "unexpected SGMII auto mode")
    struct.pack_into("<I", kernel, 0x47bb68, 0x52800001)  # mov w1, #0
    struct.pack_into("<I", kernel, 0x47bb70, 0x72a00021)  # movk w1, #1, lsl #16
    kernel[0x47bb7c:0x47bb80] = reference[0x4879e8:0x4879ec]
    match_serdes(kernel, reference)
    return kernel


def chip_id(devinfo):
    # MT6890 nvmem exports the same 200 words as atag,devinfo minus its count.
    require(len(devinfo) == 800, "expected 800 bytes from mtk-devinfo0")
    return ("%08x%08x%08x%08x" % struct.unpack_from("<4I", devinfo, 48)).encode("ascii")


def verify_identity(kernel, raw1, identity):
    """Use the OEM public key from the checked kernel. Never create a device signature."""
    verify_signature(kernel, oem_signature(raw1), identity)


def oem_signature(raw1):
    require(len(raw1) == 2 * 1024**2, "invalid raw1")
    return raw1[4096:4224] + raw1[4256:4384]


def verify_signature(kernel, sig, identity):
    require(len(sig) == 256 and re.fullmatch(b"[0-9a-f]{32}", identity), "invalid OEM signature or ID")
    pub = serialization.load_der_public_key(kernel[0x1088918:0x1088918+270])
    # Legacy factory format. This digest chain is part of the vendor ABI.
    message = hashlib.md5(hashlib.sha1(identity).digest(), usedforsecurity=False).digest()
    pub.verify(sig, message, padding.PKCS1v15(), hashes.SHA256())


def device_tree(temp, identity=None):
    dtb = temp / "phy13.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb, DTS], check=True)

    def prop(node, name, kind="s"):
        return subprocess.check_output(["fdtget", "-t", kind, dtb, node, name], text=True).strip()

    require(prop("/", "compatible").split()[-1] == "cyber,rg500l-eu-aa", "LAN board ID")
    eth = "/ethernet@15100000"
    require(prop(eth, "status") == "okay", "Ethernet disabled")
    for idx, addr in enumerate((1, 3)):
        mac = f"{eth}/mac@{idx}"
        phy = f"{eth}/mdio-bus/eth-phy@{addr}"
        require(prop(f"/sgmiisys@100{6+idx}0000", "mediatek,physpeed") == "auto"
                and prop(mac, "phy-mode") == prop(phy, "phy-mode") == "sgmii"
                and prop(mac, "phy-handle", "u") == prop(phy, "phandle", "u")
                and prop(phy, "reg", "u") == str(addr)
                and prop(phy, "compatible") == "ethernet-phy-id001c.c849"
                and prop(phy, "link-gpios", "u") == f"2 {63 + idx*2} 0"
                and prop(phy, "reset-gpios", "u") == f"2 {64 + idx*2} 1"
                and "fixed-link" not in subprocess.check_output(["fdtget", "-l", dtb, mac], text=True),
                f"unexpected port configuration: {mac}")
    if identity is not None:
        # Keep the actual chip ID out of argv, source files and build logs.
        args = prop("/chosen", "bootargs")
        marker = "X" * 32
        require("mtdpath=" not in args and "androidboot.chipid=" not in args
                and re.fullmatch(b"[0-9a-f]{32}", identity), "invalid identity arguments")
        args += " mtdpath=/dev/mtd45 androidboot.chipid=0x" + marker
        subprocess.run(["fdtput", "-t", "s", dtb, "/chosen", "bootargs", args], check=True)
        blob = dtb.read_bytes()
        require(blob.count(marker.encode()) == 1, "chip ID template")
        dtb.write_bytes(blob.replace(marker.encode(), identity))
        require(prop("/chosen", "bootargs").encode() == args[:-32].encode() + identity,
                "chip ID bootargs")
    return dtb.read_bytes()


def matched_kernel(backup):
    """Keep the Backup module ABI, PHY mappings and vendor drivers intact."""
    mtk.segments(backup, "boot", original=True)
    _, stream, config = board.kernel_info(backup)
    raw = bytearray(gzip.decompress(stream))
    require(config == (board.TARGET / "profiles/backup.kernel").read_bytes()
            and mtk.sha(raw).hex() == "495f0924e904507d87e87eb32f0cf5e26a4a18588b60c2c31e8d70ecb930b210",
            "unexpected Backup kernel")
    # Same bounds fix as OCPU. The Backup already has the 0x301 mask.
    require(struct.unpack_from("<9I", raw, 0x4879d4) ==
            (0x52810101, 0xaa1603e0, 0x72b8a001, 0x97fff114, 0x52a00022,
             0x52806021, 0x2a010001, 0xaa1603e0, 0x97fff109), "Backup SGMII")
    struct.pack_into("<I", raw, 0x4879d4, 0x52800001)
    struct.pack_into("<I", raw, 0x4879dc, 0x72a00021)
    return raw


def assemble(base, before, temp, *, matched=False, identity=None):
    boot = fw.template(base, "boot")
    dump = before / "mtd27"
    if not matched:
        require(fw.digest(dump) == BOOT_DUMP and dump.read_bytes().startswith(boot), "boot_a baseline")
    (header, _, cert), = mtk.segments(boot, "boot")
    table, kernel, _ = board.kernel_info(boot, board.OCPU_CONFIG)
    require(table[64:] == mtk.boot_tree(boot) and mtk.sha(table[64:]).hex() == board.OCPU_SHA,
            "OCPU device tree")
    backup = checked(base / "Backup/boot_a")
    updated = matched_kernel(backup) if matched else kernel_image(kernel, backup)
    if matched:
        require(identity is not None, "matched kernel requires verified device identity")
        verify_identity(updated, (base / "Backup/raw1").read_bytes(), identity)
    else:
        require(identity is None, "unexpected device-specific input")
    kernel = gzip.compress(updated, compresslevel=9, mtime=0)
    dtb = device_tree(temp, identity)
    table = bytearray(table[:64]) + dtb
    struct.pack_into(">I", table, 4, len(table))
    struct.pack_into(">I", table, 32, len(dtb))
    header = bytearray(header)
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 1648, len(table))
    header[576:596] = board.boot_id(kernel, table)
    payload = kernel.ljust(mtk.align(len(kernel), 2048), b"\0") + table.ljust(mtk.align(len(table), 2048), b"\0")
    return bytes(header), payload, cert


def build(base, before, temp, *, matched=False, identity=None):
    header, payload, cert = assemble(base, before, temp, matched=matched, identity=identity)
    return header + payload + mtk.TestSigner(fw.KEYS).sign_pair(cert, payload, header)


def embedded_id(image):
    ids = re.findall(rb" androidboot[.]chipid=0x([0-9a-f]{32})\x00", mtk.boot_tree(image))
    require(len(ids) == 1, "missing or ambiguous chip ID in matched boot")
    return ids[0]


def verify(image, before, base, *, matched=False, identity=None):
    (header, payload, _), = mtk.segments(image, "boot")
    # IKCONFIG records the original build. Verify the running code independently.
    _, stream, _ = board.kernel_info(image, board.CONFIG if matched else board.OCPU_CONFIG)
    if matched and identity is None:
        identity = embedded_id(image)
    from . import vendor
    if matched and base == vendor.DATA:
        from .matched import check_boot
        kernel = gzip.decompress(stream)
        check_boot(header+payload, kernel)
        verify_signature(kernel, (base/"oem.sig").read_bytes(), identity)
        with tempfile.TemporaryDirectory(dir=fw.WORK) as tmp:
            require(device_tree(Path(tmp), identity) == mtk.boot_tree(image), "DTB differs")
        return kernel
    with tempfile.TemporaryDirectory(dir=fw.WORK) as tmp:
        expected_header, expected_payload, _ = assemble(
            base, before, Path(tmp), matched=matched, identity=identity)
        require(header == expected_header and payload == expected_payload and
                mtk.boot_tree(image) == (Path(tmp) / "phy13.dtb").read_bytes(), "boot_a content")
    return gzip.decompress(stream) if matched else None
