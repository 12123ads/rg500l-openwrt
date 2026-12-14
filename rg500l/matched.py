"""Source build of the live RG500L-EU A slot, independent of earlier releases."""
import json
import shutil
import struct
import subprocess
import sys

from . import ROOT, board, editable, fixed, mtk, phy13_boot, phy13_root, userspace, vendor
from . import firmware as fw
from . import rootfs as fs
from .rootfs import require

PROFILE = ROOT / "port/mt6890"
COMPILED = fw.WORK / "compiled"
BOOT_TOOL = "lg6851f_mkbootimg_v2.py"


def check_compiled():
    stamp = COMPILED / "source.sha256"
    require(stamp.is_file() and stamp.read_text().strip() == userspace.input_stamp(),
            "missing or outdated IPKs: run make compile")
    subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=COMPILED, check=True)
    require(fw.digest(COMPILED / BOOT_TOOL) ==
            "e2ea6f2824d6068a823847ec4d6e29178c2d1d6f28028025d611c24945679007",
            "unexpected LG6851F boot tool")


def fingerprints(boot, ubi, kernel):
    (header, payload, _), = mtk.segments(boot, "boot")
    return dict(boot_unsigned=mtk.sha(header+payload).hex(), kernel=mtk.sha(kernel).hex(),
                rootfs_ubi=mtk.sha(ubi).hex(), rootfs_volume=mtk.sha(fs.read_ubi(ubi, fresh=True)).hex(),
                rootfs_signed=mtk.sha(fw.squash_payload(ubi)).hex())


def check_boot(unsigned, kernel):
    locked = json.loads((PROFILE / "running.json").read_text())
    require(mtk.sha(unsigned).hex() == locked["boot_unsigned"]
            and mtk.sha(kernel).hex() == locked["kernel"], "matched boot differs")


def compare(actual):
    expected = json.loads((PROFILE / "running.json").read_text())
    for key, digest in expected.items():
        require(actual[key] == digest, f"running firmware mismatch: {key} ({actual[key]})")
    print("PASS: boot header and payload, Linux Image, UBI, /dev/ubi0_0 and signed SquashFS match A")


def signed_boot(base, image, temp, identity, *, signature=None):
    # The LG6851F v2 writer accepts the whole MTK DT table as its DTB field.
    if base == vendor.DATA:
        cert = (base/"boot.cert").read_bytes()
        table = (base/"table.header").read_bytes()
    else:
        template = fw.template(base, "boot")
        (_, _, cert), = mtk.segments(template, "boot")
        table, _, _ = board.kernel_info(template, board.OCPU_CONFIG)
    dtb = phy13_boot.device_tree(temp, identity)
    table = bytearray(table[:64]) + dtb
    struct.pack_into(">I", table, 4, len(table))
    struct.pack_into(">I", table, 32, len(dtb))
    tree = temp / "dt-table.img"
    tree.write_bytes(table)
    unsigned = temp / "boot.img"
    subprocess.run([sys.executable, COMPILED / BOOT_TOOL, "--meta", PROFILE / "boot-v2.json",
                    "--kernel", image, "--dtb", tree, "--out", unsigned], check=True)
    data = unsigned.read_bytes()
    if signature is not None:
        mtk.check_pair(signature, data[2048:], data[:2048])
        return data + signature
    return data + mtk.TestSigner(fw.KEYS).sign_pair(cert, data[2048:], data[:2048])


def from_factory(base, temp, image, identity, edits):
    backup = base / "Backup"
    kernel = phy13_boot.matched_kernel(fs.checked(backup / "boot_a"))
    phy13_boot.verify_identity(kernel, (backup / "raw1").read_bytes(), identity)
    image.write_bytes(kernel)
    source = fs.read_ubi(fs.checked(backup / "rootfs_a"))
    used = struct.unpack_from("<Q", source, 40)[0]
    sig = (backup / "rootfs_sig_a").read_bytes()
    mtk.check_pair(sig[:3680], source[:mtk.align(used)], b"", original=True)
    del source
    assembly = {}

    def compile_vendor(root):
        phy13_root.install_confirmation(root)
        assembly.update(fixed.compile_all(root, image, temp, COMPILED, custom=edits is not None))

    ubi, _, report = fs.build(backup, temp / "unsigned", temp, COMPILED, edits,
                              finalize=compile_vendor)
    return ubi, assembly, report


def build(base, temp, stage, identity, *, edits=None, signature=None):
    check_compiled()
    image = temp / "Image"
    if base == vendor.DATA:
        ubi, assembly, report = vendor.materialize(temp, image, COMPILED, edits, identity)
    else:
        ubi, assembly, report = from_factory(base, temp, image, identity, edits)
    boot = signed_boot(base, image, temp, identity, signature=signature)
    actual = fingerprints(boot, ubi, image.read_bytes())
    if edits is None:
        compare(actual)
    report.update(status="Matched A" if edits is None else "Custom A, offline tests only",
                  signatures="verified running A pairs" if signature is not None else "fresh RSA-PSS",
                  upstream="13179415360/openwrt-mt6990-lg6851f@a40df9a5afb46716dea799acea69f17480df4d82",
                  ipk_inputs=userspace.input_stamp(), hashes=actual,
                  compiled_assembly=assembly, inventory=editable.inventory(
                      temp / "check", stage / "inventory", matched=True),
                  signed_partitions=["boot_a", "rootfs_sig_a", "rootfs_a"])
    (stage/"build.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    shutil.copyfile(COMPILED/"sdk.config", stage/"mt6890.config")
    shutil.copyfile(COMPILED/"SHA256SUMS", stage/"compile.sha256")
    return boot, ubi
