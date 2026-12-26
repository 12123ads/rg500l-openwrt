"""Build LK slot images using the configured OpenWrt board and kernel."""
import gzip
import hashlib
import os
import re
import shutil
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

from kernel import mtk, pack
from kernel.mtk import require
from . import HERE, TOP, WORK

TREE = WORK / "openwrt"
TARGET = "target-aarch64_cortex-a53_musl"


def toolchain():
    """The one cross-compiler and its environment for target programs.

    Returns (cc, env) with ARCH, CROSS_COMPILE and STAGING_DIR set, matching
    the OpenWrt build. Kbuild and standalone compiles both use it.
    """
    staging = TREE / "staging_dir"
    (cc,) = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(os.environ, STAGING_DIR=str(staging), ARCH="arm64",
               CROSS_COMPILE=str(cc)[:-3], LC_ALL="C",
               PATH=str(staging / "host/bin") + ":" + os.environ["PATH"],
               KBUILD_BUILD_USER="rg500l", KBUILD_BUILD_HOST="ubi-test",
               KBUILD_BUILD_VERSION="1",
               KBUILD_BUILD_TIMESTAMP="2026-12-14 00:00:00 UTC")
    return cc, env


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


MED_RESIDENT_SERIAL = 39
MED_RESIDENT_DT = b"rg500l,med-resident"
MED_RESIDENT_MARKER = b"RG-MED resident transport"
MED_START = b"rg500l_med_start"
MED_TRIAL_MARKER = b"RG-MED physical first-start trial"
MED_TRIAL_CONFIG = {"CONFIG_RG500L_MED_TRIAL=y", "CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT=y"}
MED_RESIDENT_CONFIG = {"CONFIG_RG500L_MED=y", "CONFIG_RG500L_MED_RESIDENT=y",
                       "CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT=y", "CONFIG_REGULATOR=y"}
MED_LAB_DT = (b"rg500l,med-trial", b"rg500l,med-peer", b"rg500l,med-ram",
              b"med-trial\0", b"med-peer\0", b"med-ram\0")
MED_LAB_KERNEL = (MED_TRIAL_MARKER, b"rg500l_med_peer_start\0",
                  b"RG-AB policy med-peer\n", b"RG-AB policy med-ram\n")


def med_resident(serial):
    """Build default only; verifiers read the authenticated image's mode."""
    if serial <= MED_RESIDENT_SERIAL:
        return serial == MED_RESIDENT_SERIAL
    return "CONFIG_RG500L_MED_RESIDENT=y" in (HERE / "target/config-6.18").read_text().splitlines()


def check_med_mode(serial, med):
    require(type(med) is bool and (serial is None or serial > MED_RESIDENT_SERIAL or
            med == (serial == MED_RESIDENT_SERIAL)), "MED mode conflicts with historical release")


USB_FFS = {"CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_FS=y", "CONFIG_DMA_SHARED_BUFFER=y"}


def check_adb(kernel, tree):
    require(ADB_LAB not in tree and USB_FFS.issubset(image_config(kernel)),
            "expected built-in FunctionFS without the old diagnostic profile")


def nand_tree(tree, *, serial=None, slot=None, med=None):
    from . import abrelease, mtdpolicy, upgrade

    require(not any(tag in tree for tag in (USB3_LAB, ADB_LAB, SIM_LAB, RESTART_LAB, FORWARD_LAB,
                                             b"rg500l,ppe-learn-lab", b"rg500l,radio-thermal-lab",
                                             *MED_LAB_DT)), "RAM trial device tree not allowed on NAND")
    if serial is None and slot is None and not any(tag in tree for tag in
            (b"rg500l,release", MED_RESIDENT_DT, b"rg500l,ab-a", b"rg500l,ab-b")):
        return tree  # Native board, before adding signed per-slot bindings.
    with upgrade.memory(tree) as fd:
        def get(*args):
            result = subprocess.run(["fdtget", upgrade.proc(fd), *args], pass_fds=(fd,), capture_output=True)
            require(result.returncode == 0, "invalid release device tree property")
            return result.stdout.split()

        def prop(node, name):
            return bytes(int(byte, 16) for byte in get("-t", "bx", node, name))

        identity = prop("/chosen", "rg500l,release")
        fields = identity.removesuffix(b"\0").decode("ascii").splitlines()
        require(len(fields) == 3 and fields[0].isdigit(), "invalid chosen release identity")
        number, batch, active = int(fields[0]), fields[1], fields[2]
        require(identity == abrelease.marker(number, batch, active) + b"\0" and
                (serial is None or serial == number) and (slot is None or slot == active),
                "wrong chosen release identity")
        action = mtdpolicy.release_action(active).encode()
        require(prop("/chosen", "rg500l,action") == action + b"\0", "wrong chosen release action")
        selectors = [p for p in get("-p", NAND_PATH) if p.startswith(b"rg500l,")]
        require(selectors == [b"rg500l," + action] and not prop(NAND_PATH, selectors[0]),
                "wrong NAND release selector")
        chosen = get("-p", "/chosen")
        resident = MED_RESIDENT_DT in chosen
        check_med_mode(number, resident)
        require((med is None or med == resident) and
                (MED_RESIDENT_DT in tree) == resident and
                chosen.count(MED_RESIDENT_DT) == int(resident) and
                (not resident or not prop("/chosen", MED_RESIDENT_DT)), "invalid chosen MED resident marker")
        keys = {b"rg500l," + name for name in (b"action", b"kernel-sha256", b"root-sha256",
                b"root-lebs", b"data-lebs", b"release", b"preinit-sha256")}
        if resident:
            keys.add(MED_RESIDENT_DT)
        actual = [key for key in chosen if key.startswith(b"rg500l,")]
        require(set(actual) == keys and len(actual) == len(keys), "unexpected chosen release properties")
        require(get("/", "compatible")[0] == b"cyber,rg500l-eu-aa" and
                PPE_PROPERTY.encode() in get("-p", "/ethernet@15100000"), "wrong production board")
        if resident:
            panic = [arg for arg in get("-t", "s", "/chosen", "bootargs") if arg.startswith(b"panic=")]
            require(panic == [b"panic=8"], "wrong resident panic timeout")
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


def check_kernel(data, *, serial=None, med=False):
    check_med_mode(serial, med)
    resident = med
    require(not any(tag in data for tag in MED_LAB_KERNEL), "unqualified MED-MCU trial kernel")
    if resident:
        require(MED_RESIDENT_MARKER in data and MED_START + b"\0" in data,
                "missing MED resident transport or PID 1 endpoint")
    else:
        require(not any(tag in data for tag in (b"rg_med_register_owner", b"MED stop unconfirmed",
                                                MED_RESIDENT_MARKER, MED_START + b"\0")),
                "unqualified MED-MCU transport")
    lines = set(image_config(data))
    forbidden = ["RG500L_MED_TRIAL", "RG500L_MED_PEER"]
    if resident:
        require(MED_RESIDENT_CONFIG <= lines, "incomplete MED resident kernel configuration")
    else:
        forbidden += ["RG500L_MED", "RG500L_MED_RESIDENT", "MTK_TINYSYS_MEDMCU_SUPPORT"]
    require(not any(f"CONFIG_{key}={mode}" in lines for key in forbidden for mode in ("y", "m")),
            "unqualified MED-MCU configuration")
    features = """ARM64 RELOCATABLE ARCH_MEDIATEK COMMON_CLK_MT6890 MEDIATEK_WATCHDOG PSTORE_CONSOLE
        MTD_RAW_NAND MTD_NAND_MTK MTD_UBI MTD_UBI_BLOCK YAFFS_FS JFFS2_LZMA
        PINCTRL_MT6880 NET_MEDIATEK_SOC REALTEK_PHY MTK_ECCCI_DRIVER MTK_NET_CCMNI
        USB_MTU3 USB_CONFIGFS_ECM OVERLAY_FS
        BLK_DEV_INITRD VIRTIO_NET VIRTIO_MMIO SERIAL_AMBA_PL011_CONSOLE""".split()
    missing = [key for key in features if f"CONFIG_{key}=y" not in lines]
    require(not missing, "missing built-in options: " + ", ".join(missing))
    return lines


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


INITRD = "usr/rg-ubi.cpio.gz"
RAM_MARKERS = (b"rg500l,ppe-learn-lab", b"rg500l,radio-thermal-lab",
               ADB_LAB, FORWARD_LAB, RESTART_LAB, SIM_LAB,
               b"RG-PEER read-only A and misc", *MED_LAB_KERNEL)

NAND_PATH = "/nfi@11005000/nand@0"
PARTITIONS_PATH = NAND_PATH + "/partitions"
PPE_PROPERTY = "rg500l,ppe-forward"


def release_tree(key, volume, slot, *, serial, batch, preinit, med=None):
    from .abrelease import marker
    from . import mtdpolicy, ubi
    identity = marker(serial, batch, slot).decode("ascii")
    require(isinstance(preinit, str) and re.fullmatch("[0-9a-f]{64}", preinit), "invalid release boot binding")
    action = mtdpolicy.release_action(slot)
    count, remainder = divmod(len(volume), ubi.LEB)
    require(not remainder and 24 <= count <= 32, "invalid release root size")
    chosen = {"action": action, "kernel-sha256": key,
              "root-sha256": hashlib.sha256(volume).hexdigest(),
              "root-lebs": str(count), "data-lebs": str(940 - count),
              "release": identity.replace("\n", "\\n"), "preinit-sha256": preinit}
    if med is None:
        med = med_resident(serial)
    check_med_mode(serial, med)
    if med:
        chosen["med-resident"] = None
    return _board_tree(chosen, mtdpolicy.release_policy(slot, serial=serial), serial, slot)


def _board_tree(chosen, parts, serial, slot):
    """Append only release bindings to OpenWrt's prepared board source."""
    require(re.fullmatch("[0-9a-f]{64}", chosen["kernel-sha256"]), "invalid kernel digest")
    action = chosen["action"]
    lines = [f'/include/ "{BOARD.name}"', "&{/chosen} {"]
    for key, value in chosen.items():
        lines.append(f'    rg500l,{key};' if value is None else f'    rg500l,{key} = "{value}";')
    lines += ["};", "&{" + NAND_PATH + "} { rg500l," + action + "; };"]
    for _, start, _, writable in parts:
        if writable:
            lines.append(f"&{{{PARTITIONS_PATH}/partition@{start:x}}} "
                         "{ /delete-property/ read-only; };")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        dt = Path(tmp) / "slot.dtb"
        subprocess.run(["dtc", "-q", "-i", BOARD.parent, "-I", "dts", "-O", "dtb", "-o", dt, "-"],
                       input="\n".join(lines).encode(), check=True)

        def get(*args):
            return subprocess.check_output(["fdtget", dt, *args], text=True).split()

        require(get("/", "compatible")[0] == "cyber,rg500l-eu-aa" and
                PPE_PROPERTY in get("-p", "/ethernet@15100000"), "wrong production board")
        nodes = get("-l", PARTITIONS_PATH)
        require(nodes == [f"partition@{start:x}" for _, start, _, _ in parts],
                "unexpected native AB256 partition order")
        for prop, expected in (("label", [name for name, *_ in parts]),
                               ("reg", [str(n) for _, start, size, _ in parts for n in (start, size)])):
            require(get(*(arg for node in nodes for arg in (PARTITIONS_PATH + "/" + node, prop))) == expected,
                    "changed native AB256 partition " + prop)
        return nand_tree(dt.read_bytes(), serial=serial, slot=slot)


def check_release_tree(tree, key, volume, slot, *, serial, batch, preinit):
    """Check signed slot bindings without the current build's board template."""
    from . import abrelease, mtdpolicy, upgrade, ubi

    require(len(volume) % ubi.LEB == 0 and 24 <= len(volume) // ubi.LEB <= 32,
            "invalid signed root size")
    nand_tree(tree, serial=serial, slot=slot)
    expected = {"action": "ab-" + slot, "kernel-sha256": key,
                "root-sha256": hashlib.sha256(volume).hexdigest(),
                "root-lebs": str(len(volume) // ubi.LEB),
                "data-lebs": str(940 - len(volume) // ubi.LEB),
                "release": abrelease.marker(serial, batch, slot).decode(), "preinit-sha256": preinit}
    with upgrade.memory(tree) as fd:
        def get(*args):
            return subprocess.check_output(["fdtget", upgrade.proc(fd), *args], pass_fds=(fd,)).split()

        parts = mtdpolicy.release_policy(slot, serial=serial)
        nodes = get("-l", PARTITIONS_PATH)
        require(nodes == [f"partition@{start:x}".encode() for _, start, _, _ in parts],
                "unexpected signed partition order")
        paths = [PARTITIONS_PATH + "/" + node.decode() for node in nodes]
        for prop, values in (("label", [name.encode() for name, *_ in parts]),
                             ("reg", [str(n).encode() for _, start, size, _ in parts for n in (start, size)])):
            require(get("-t", "s" if prop == "label" else "u",
                        *(arg for path in paths for arg in (path, prop))) == values,
                    "changed signed partition " + prop)
        for path, (_, _, _, writable) in zip(paths, parts, strict=True):
            properties = get("-p", path)
            require(set(properties) == ({b"label", b"reg"} if writable else {b"label", b"reg", b"read-only"}) and
                    len(properties) == (2 if writable else 3) and
                    (writable or not get("-t", "bx", path, "read-only")), "changed signed partition permissions")
        for name, value in expected.items():
            raw = subprocess.check_output(["fdtget", "-t", "bx", upgrade.proc(fd),
                                           "/chosen", "rg500l," + name], pass_fds=(fd,))
            require(bytes(int(v, 16) for v in raw.split()) == value.encode() + b"\0",
                    "wrong signed slot binding: " + name)
    return MED_RESIDENT_DT in tree


def release_ramdisk(kernel):
    """Find the unique bounded gzip/newc archive in an authenticated Image."""
    from . import adb

    found = []
    for match in re.finditer(b"\x1f\x8b\x08", kernel):
        start = match.start()
        stream = zlib.decompressobj(31)
        try:
            raw = stream.decompress(memoryview(kernel)[start:], (32 << 20) + 1)
        except zlib.error:
            continue
        if not raw.startswith(b"070701"):
            continue
        require(stream.eof and len(raw) <= 32 << 20, "invalid embedded initramfs gzip")
        files = adb.members(raw, ("init", "resident-preinit"))
        require(files.keys() == {"init", "resident-preinit"}, "incomplete embedded initramfs")
        end = len(kernel) - len(stream.unused_data)
        found.append(kernel[start:end])
    require(len(found) == 1, "expected one embedded release initramfs")
    return found[0]


def _initramfs_config(linux):
    """Embed the persistboot initramfs and ignore any bootloader initrd."""
    path = linux / "usr/Kconfig"
    text = path.read_text()
    gate = ('config INITRAMFS_FORCE\n'
            '\tbool "Ignore the initramfs passed by the bootloader"\n'
            '\tdepends on CMDLINE_EXTEND || CMDLINE_FORCE\n')
    require(text.count(gate) == 1, "unexpected initramfs Kconfig")
    path.write_text(text.replace(gate, gate.rstrip() + " || ARM64\n"))
    subprocess.run(["scripts/config", "--set-str", "INITRAMFS_SOURCE", INITRD,
                    "-e", "INITRAMFS_FORCE", "-e", "WATCHDOG_SYSFS"], cwd=linux, check=True)


def kernel(folder, ramdisk, slot, serial, *, ppe, med=None):
    """Build one signed slot's kernel from the native OpenWrt tree.

    Only the per-slot partition table and the embedded initramfs differ, so
    Kbuild reuses the tree's objects. The result is checked against the same
    configuration, policy and initramfs boundary the verifier uses.
    """
    from . import mtdpolicy, upgrade

    require(type(serial) is int and serial >= 10, "release kernels require a v2 serial")
    source = kernel_dir() / "linux-6.18.67"
    linux = folder.parent / "linux"
    if not linux.exists():
        subprocess.run(["cp", "-a", "--reflink=auto", source, linux], check=True)
        shutil.copyfile(linux / ".config.set", linux / ".config")
        _initramfs_config(linux)
    if med is None:
        med = med_resident(serial)
    check_med_mode(serial, med)
    mode = "-e" if med else "-d"
    subprocess.run(["scripts/config", "-d", "RG500L_MED_TRIAL", "-d", "RG500L_MED_PEER",
                    mode, "RG500L_MED", mode, "RG500L_MED_RESIDENT",
                    "-e" if serial >= 39 else "-d", "REGULATOR",
                    mode, "MTK_TINYSYS_MEDMCU_SUPPORT"], cwd=linux, check=True)
    (linux / "drivers/mtd/nand/raw/rg500l-parts.h").write_text(mtdpolicy.parts_header(slot, serial))
    (linux / INITRD).write_bytes(ramdisk)
    # Reuse OpenWrt's exact compiler flags so Kbuild can reuse unchanged objects.
    from . import HERE, fullimage
    env = dict(os.environ, TOPDIR=str(TREE), TARGET_BUILD="1", SOURCE_DATE_EPOCH=str(fullimage.EPOCH))
    subprocess.run(["make", "-j" + os.environ.get("FW_JOBS", "8"), "-f", "Makefile",
                    "-f", HERE / "target/release.mk", f"LINUX_DIR={linux}", "rg-slot-kernel"],
                   cwd=TREE / "target/linux/mediatek", env=env, check=True)
    data = upgrade.read(linux / "arch/arm64/boot/Image", DT_ADDR - LOAD_ADDR)
    check_release_kernel(data, ramdisk, slot, serial=serial, ppe=ppe, med=med)
    return data


def check_release_kernel(kernel, ramdisk, slot, *, serial, ppe, med=False):
    from . import adb, mtdpolicy

    action = mtdpolicy.release_action(slot)
    require(kernel.count(ramdisk) == 1 and b"RG-AB policy " + action.encode() + b"\n" in kernel,
            "wrong release kernel, NAND policy or initramfs")
    require(not any(tag in kernel for tag in RAM_MARKERS), "RAM-only marker in a release kernel")
    config = check_kernel(kernel, serial=serial, med=med)
    files = adb.members(gzip.decompress(ramdisk), ("init", "resident-preinit"))
    require(files.keys() == {"init", "resident-preinit"}, "incomplete release initramfs")
    init, hook = files["init"], files["resident-preinit"]
    selector = ("/proc/device-tree" + NAND_PATH + "/rg500l," + action).encode() + b"\0"
    require(b"RG-OVERLAY verified resident\n" in init and b"WDTFD\0" in init and selector in init and
            b"/tmp/rg500l-resident-state" in hook and f'"bootslot={slot}"'.encode() in hook,
            "wrong persistent release initramfs")
    require(not any(tag in member for member in (init, hook) for tag in
                    (b"RG-PEER", b"/sys/kernel/rg500l_med_peer_start", MED_TRIAL_MARKER)),
            "MED trial initramfs in release")
    resident = med
    for tag in (b"/sys/kernel/" + MED_START + b"\0", b"/proc/device-tree/chosen/" + MED_RESIDENT_DT + b"\0"):
        require((tag in init) == resident, "MED PID 1 differs from release kernel")
    required = {"CONFIG_INITRAMFS_FORCE=y", "CONFIG_WATCHDOG_SYSFS=y", "CONFIG_UBIFS_FS=y",
                "CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y", "CONFIG_WATCHDOG_OPEN_TIMEOUT=60",
                "CONFIG_MTD_UBI_BEB_LIMIT=20", "CONFIG_MTD_UBI_BLOCK=y",
                f'CONFIG_INITRAMFS_SOURCE="{INITRD}"'}
    forbidden = {"CONFIG_MTD_CMDLINE_PARTS=y", "CONFIG_MTD_PARTITIONED_MASTER=y",
                 "CONFIG_MTD_UBI_FASTMAP=y", "CONFIG_MTD_NAND_NANDSIM=y", "CONFIG_CMDLINE_FORCE=y"}
    if resident:
        required.add("CONFIG_PANIC_TIMEOUT=1")
    require(required <= config and not forbidden & config, "wrong release kernel configuration")
    require(USB_FFS <= config, "release kernel needs built-in FunctionFS")
    if ppe:
        require(all(tag in kernel for tag in (b"rg500l,ppe-forward\0", b"mt6890_ppe_xmit",
                                              b"mt6890_ppe_forget")) and
                {"CONFIG_NF_FLOW_TABLE=m", "CONFIG_NFT_FLOW_OFFLOAD=m"} <= config,
                "expected resident PPE forwarding in the release kernel")
    else:
        require(b"mt6890_ppe_xmit" not in kernel, "PPE is not part of this release profile")
    return config
