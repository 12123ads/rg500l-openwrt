"""Verify a private, pinned RAM trial without an OpenWrt build tree or device."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zlib

from kernel import pack, mtk
from kernel.mtk import require
from . import HERE, TOP, adb, image, upgrade

PROFILES = ("cellular", "ppe-forward", "ppe-radio", "ppe-probe", "usb3", "sim-eint", "restart")
TIMER = "lib/preinit/01_rg500l_trial"
TRIAL = "etc/rg500l-trial"
PPE = "etc/uci-defaults/99-rg500l-ppe"
MODEM = "opt/rg500l/vendor/usr/bin/ql_datacall"


def canonical_tree(profile):
    require(profile in PROFILES, "unrecognized RAM profile")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        for part in ("mt6890.dtsi", "ab256.dtsi", "controls.dtsi", "ports.dtsi", "phy13.dtsi",
                     "ports-usb3.dtsi", "modem-eint.dtsi", "rg500l.dts"):
            s = (TOP / "kernel" / part).read_text()
            if part == "phy13.dtsi":
                s = s.replace('"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"',
                              '"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"')
            if part == "rg500l.dts":
                s = s.replace(" ubi.mtd=28 ubi.block=0,0", "")
            (d / part).write_text(s)
        with (d / "rg500l.dts").open("a") as f:
            f.write('\n/include/ "controls.dtsi"\n/include/ "ports.dtsi"\n')
            if profile in ("usb3", "sim-eint"):
                f.write('/include/ "' + ("ports-usb3" if profile=="usb3" else "modem-eint") + '.dtsi"\n')
            elif profile != "cellular":
                flag = {"ppe-forward": "ppe-forward", "restart": "normal-restart", "ppe-probe": "ppe-learn", "ppe-radio": "radio-thermal"}[profile]
                f.write("&{/chosen} { rg500l," + flag + "-lab; };\n")
        return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", "rg500l.dts"],
                                       cwd=d, timeout=10)


def archive(kernel):
    found = None
    for match in re.finditer(b"\x1f\x8b\x08", kernel):
        stream = zlib.decompressobj(31)
        try:
            raw = stream.decompress(memoryview(kernel)[match.start():], 64 << 20)
        except zlib.error:
            continue
        if not raw.startswith(b"070701"):
            continue
        require(stream.eof and found is None, "ambiguous or oversized embedded userland")
        found = raw
    require(found is not None, "missing embedded userland")
    return found


def check(path, pin, profile):
    raw = upgrade.read(path, pack.BOOT_SIZE)
    require(hashlib.sha256(raw).hexdigest() == pin, "wrong trial receipt")
    tree = canonical_tree(profile)
    size = mtk.u32(raw, 8)
    require(0 < size < len(raw)-pack.PAGE, "invalid RAM image length")
    upgrade.inflate(raw[pack.PAGE:pack.PAGE+size], image.DT_ADDR-image.LOAD_ADDR)
    kernel = image.validated(raw, tree)
    image.check_kernel(kernel)
    image.check_adb(kernel, tree)
    image.check_usb3(kernel, tree, profile=="usb3")
    require((image.RESTART_LAB in kernel) == (profile == "restart") and
            (image.SIM_PROPERTY in kernel) == (profile=="sim-eint") and
            (b"mt6890_ppe_xmit" in kernel) == profile.startswith("ppe-") and
            (b"rg500l,radio-thermal-lab" in kernel) == (profile=="ppe-radio"),
            "mismatched kernel trial features")
    files = adb.members(archive(kernel), (TIMER, TRIAL, MODEM, PPE, "sbin/rgfull", "etc/rg500l/model", *adb.PATHS, *adb.OBSOLETE))
    require(files.get(TRIAL) == b"RAM\n" and files.get(TIMER) == (HERE / "files" / TIMER).read_bytes()
            and "etc/rg500l/model" not in files and "sbin/rgfull" not in files,
            "missing rollback or conflicting resident profile")
    require(MODEM in files and (PPE in files) == (profile in ("ppe-radio", "ppe-forward")), "unexpected forwarding defaults")
    adb.verify(files)
    return hashlib.sha256(kernel).hexdigest()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("boot", type=Path)
    parser.add_argument("pin")
    args = parser.parse_args()
    digest = check(args.boot.absolute(), args.pin, args.profile)
    print("PASS", args.profile, "signed cellular RAM and rollback, kernel", digest)
