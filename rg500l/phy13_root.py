"""Use the verified read-only layer only, with an A-only boot confirmation."""
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from . import ROOT, board, mtk
from . import firmware as fw
from . import rootfs as fs
from .rootfs import require

DONE = "etc/init.d/zmtk_boot_done"
TRIAL = ROOT / "files/phy13/zmtk_boot_done"


def original(before):
    data = fs.read_ubi((before / "mtd29").read_bytes())
    size = struct.unpack_from("<Q", data, 40)[0]
    payload = data[:mtk.align(size)]
    profile = json.loads((board.TARGET / "profiles/current.json").read_text())
    require(mtk.sha(payload).hex() == profile["rootfs_sig"], "unexpected A root volume")
    mtk.check_pair((before / "mtd28").read_bytes()[:3680], payload, b"")
    return payload


def build(base, before, temp):
    source = original(before)
    squash = temp / "root.sqfs"
    squash.write_bytes(source)
    root = temp / "root"
    fs.extract(squash, root)
    install_confirmation(root)
    data, _, _ = fs.pack(root, source, temp)
    return data


def install_confirmation(root):
    script = root / DONE
    require(script.is_file() and not script.is_symlink() and script.stat().st_nlink == 1
            and ('ab_image_sync "_b"' in script.read_text() or script.read_bytes() == TRIAL.read_bytes()), "unexpected boot confirmation")
    script.write_bytes(TRIAL.read_bytes())


def verify_modules(kernel, root):
    """Resolve __versions for the exact Backup 5.15.150 build used by matched_kernel."""
    # The signed kernel's PREL32 __ksymtab + __ksymtab_gpl are followed by
    # the corresponding 32-bit CRC tables in identical order.
    first, crcs = 0xc06370, 0xc246f4
    exports = {}
    for index, pos in enumerate(range(first, crcs, 12)):
        name = pos + 4 + struct.unpack_from("<i", kernel, pos + 4)[0]
        symbol = kernel[name:kernel.index(b"\x00", name)].decode("ascii")
        exports[symbol] = mtk.u32(kernel, crcs + index * 4)
    require(len(exports) == 10315 and "module_layout" in exports, "unexpected kernel exports")

    def symbols(module, kind):
        # Only read ELF metadata, never ask the host to load a target module.
        result = subprocess.run(["modprobe", "--show-" + kind, module.resolve()],
                                text=True, capture_output=True, env={"LC_ALL": "C"})
        if kind == "exports" and result.returncode and "No data available" in result.stderr:
            return {}
        result.check_returncode()
        return {symbol: int(crc, 16) for crc, symbol in
                (line.split() for line in result.stdout.splitlines())}

    modules = sorted((root / "lib/modules/5.15.150").glob("*.ko"))
    require(len(modules) == 175, "incomplete kernel module set")
    for module in modules:
        require(b"vermagic=5.15.150 SMP mod_unload modversions aarch64\0" in module.read_bytes(),
                "module version: " + module.name)
        extra = symbols(module, "exports")
        require(not exports.keys() & extra.keys(), "duplicate export: " + module.name)
        exports.update(extra)
    count = 0
    for module in modules:
        required = symbols(module, "modversions")
        require("module_layout" in required, "missing modversions: " + module.name)
        for symbol, expected in required.items():
            require(exports.get(symbol) == expected, f"{module.name}: ABI mismatch for {symbol}")
        count += len(required)
    print(f"PASS: {len(modules)} kernel modules, {count} versioned imports")


def verify(image, before, *, kernel=None, expected=None):
    with tempfile.TemporaryDirectory(dir=fw.WORK) as td:
        tmp = Path(td)
        squash = tmp / "root.sqfs"
        if kernel is None:
            squash.write_bytes(original(before))
            fs.extract(squash, tmp / "baseline")
            expected = fs.contents(tmp / "baseline")
            expected[DONE] = (expected[DONE][0], fw.digest(TRIAL))
        squash.write_bytes(fw.squash_payload(image))
        root = tmp / "root"
        fs.extract(squash, root)
        if expected is not None:
            require(fs.contents(root) == expected, "unexpected change to signed root filesystem")
        require(not (root / DONE).is_symlink() and fw.digest(root / DONE) == fw.digest(TRIAL),
                "unexpected A boot confirmation")
        require((root / "etc/rc.d/S99zmtk_boot_done").resolve() == root / DONE
                and (root / "etc/rc.d/S19dnsmasq").is_file()
                and (root / "usr/sbin/dnsmasq").is_file(), "startup services")
        if kernel is not None:
            verify_modules(kernel, root)
        subprocess.run(["sh", "-n", root / DONE], check=True)
        subprocess.run([ROOT / "scripts/smoke.sh", root], check=True)
