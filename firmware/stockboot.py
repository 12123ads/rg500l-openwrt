"""Bind the unchanged 500L kernel to this device and an AB256 trial slot.

The identity format follows the previously verified phy13_boot implementation.
This module never generates a device authorization or writes a device.
"""
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from kernel import mtk, pack
from kernel.mtk import require
from . import TOP, WORK, mtdpolicy, stock618, upgrade

PUBLIC_KEY_OFFSET = 0x11f64e8
PUBLIC_KEY_BYTES = 270
SLOT_PROPERTY = "rg500l,stock-slot"
# The retained LK reserves a fixed 40 MiB, unlike the stock LK which clips
# its reservation at pstore. Keep the Image's 2 MiB alignment and fit below
# the same-unit Preloader's pstore reservation at 0x42880000.
KERNEL_ADDR = 0x40000000
LK_KERNEL_RESERVE = 0x2800000
PSTORE_START = 0x42880000
DIAGNOSTIC_ARGS = ("panic=8", "oops=panic", "initcall_debug", "ignore_loglevel",
                   "ramoops.record_size=4096", "ramoops.ftrace_size=4096")


def chip_id(devinfo):
    """MT6890's 200-word nvmem body, also present after the atag word count."""
    require(len(devinfo) == 800, "expected 800-byte MT6890 devinfo")
    return ("%08x%08x%08x%08x" % struct.unpack_from("<4I", devinfo, 48)).encode("ascii")


def verify_identity(release, devinfo, raw1):
    """Verify the existing factory signature; never manufacture or repair it."""
    require(len(raw1) == 2 << 20, "expected the complete raw1 partition")
    identity = chip_id(devinfo)
    size = mtk.u32(release.boot, 8)
    image = upgrade.inflate(release.boot[pack.PAGE:pack.PAGE + size], stock618.IMAGE_BYTES)
    require(hashlib.sha256(image).hexdigest() == stock618.IMAGE_SHA256,
            "wrong stock kernel for device identity")
    public = serialization.load_der_public_key(
        image[PUBLIC_KEY_OFFSET:PUBLIC_KEY_OFFSET + PUBLIC_KEY_BYTES])
    signature = raw1[4096:4224] + raw1[4256:4384]
    # The digest chain is the factory ABI, shared with the old successful port.
    message = hashlib.md5(hashlib.sha1(identity).digest(), usedforsecurity=False).digest()
    public.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
    return identity


def device_tree(release, identity, slot, *, root_lebs, data_lebs, diagnostic=False):
    require(type(diagnostic) is bool, "invalid diagnostic mode")
    require(slot in ("a", "b"), "invalid stock slot")
    require(type(root_lebs) is int and type(data_lebs) is int
            and root_lebs > 0 and data_lebs >= 128 and root_lebs + data_lebs <= 940,
            "invalid stock volume reservations")
    require(re.fullmatch(rb"[0-9a-f]{32}", identity) is not None, "invalid chip ID")
    original = mtk.boot_tree(release.boot)
    require(hashlib.sha256(original).hexdigest() == stock618.DTB_SHA256,
            "wrong stock device tree")
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockboot-") as name:
        dtb = Path(name) / "board.dtb"
        dtb.write_bytes(original)
        args = subprocess.check_output(
            ["fdtget", "-t", "s", dtb, "/chosen", "bootargs"], text=True).strip()
        tokens = args.split()
        for key, value in (("ubi.mtd", "28"), ("root", "/dev/ubiblock0_0"),
                           ("rootfstype", "squashfs"), ("mtdpath", "/dev/mtd45"),
                           ("fstools_overlay_name", "rootfs_data")):
            require([t for t in tokens if t.startswith(key + "=")] == [key + "=" + value],
                    "unexpected stock root argument: " + key)
        require(not any(t.startswith(("bootslot=", "androidboot.chipid=")) for t in tokens),
                "stock tree already carries a device or slot identity")
        if diagnostic:
            args += " " + " ".join(DIAGNOSTIC_ARGS)
        # Keep the actual device ID out of command arguments and build logs.
        marker = "X" * 32
        subprocess.run(["fdtput", "-t", "s", dtb, "/chosen", "bootargs",
                        args + " androidboot.chipid=0x" + marker], check=True)
        subprocess.run(["fdtput", "-t", "s", dtb, "/chosen", SLOT_PROPERTY, slot], check=True)
        for prop, value in (("rg500l,stock-root-lebs", root_lebs),
                            ("rg500l,stock-data-lebs", data_lebs)):
            subprocess.run(["fdtput", "-t", "u", dtb, "/chosen", prop, str(value)], check=True)
        data = dtb.read_bytes()
        require(data.count(marker.encode()) == 1, "ambiguous identity placeholder")
        return data.replace(marker.encode(), identity)


def build(release, devinfo, raw1, *, slot, root_lebs, data_lebs, signer=None,
          diagnostic=False):
    """Return an offline signed boot. Deployment needs media and rollback gates."""
    mtdpolicy.check_factory()
    identity = verify_identity(release, devinfo, raw1)
    dtb = device_tree(release, identity, slot, root_lebs=root_lebs, data_lebs=data_lebs,
                      diagnostic=diagnostic)
    size = mtk.u32(release.boot, 8)
    kernel = release.boot[pack.PAGE:pack.PAGE + size]
    require(KERNEL_ADDR % (2 << 20) == 0
            and KERNEL_ADDR + LK_KERNEL_RESERVE <= PSTORE_START,
            "stock kernel reservation overlaps retained Preloader memory")
    header, payload = pack.unsigned(kernel, dtb, kernel_addr=KERNEL_ADDR)
    signer = mtk.TestSigner(TOP / "private/keys") if signer is None else signer
    template = upgrade.read(TOP / "private/vendor/boot.cert", 8192)
    signature = signer.sign_pair(template, payload, header)
    boot = header + payload + signature
    require(len(boot) < pack.BOOT_SIZE, "stock boot exceeds the slot")
    mtk.check_pair(signature, payload, header)
    require(boot[pack.PAGE:pack.PAGE + size] == kernel
            and hashlib.sha256(kernel).hexdigest() == stock618.KERNEL_GZIP_SHA256,
            "stock compressed kernel changed")
    require(mtk.boot_tree(boot) == dtb, "stock boot tree changed during packing")
    return boot
