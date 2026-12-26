"""Offline kernel/initramfs delta for one unconfirmed B38 MED boot."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel.mtk import require
from firmware import HERE, TOP, abbuild, abrelease, fullimage, image, mtdpolicy, root, ubi, upgrade

SOURCE = TOP / "kernel/src"
PATCH = HERE / "experiments/med-pit-credit.patch"
PEER_INIT = HERE / "nand/01_rg500l_peer"
PID1_PATCH = HERE / "nand/persistboot-peer.patch"
ACTION = "med-peer"
MASK = "0x0000040000000000ULL"  # Only rootfs_b, MTD42.
RELEASE = abrelease.marker(38, "8762b30ebcc98de6a06441bf19a8e275", "b")
B38_DTB = "3cdc961e984220d68a53f8c872fbd6b228bd356e211396d824edf670a0c3a43e"
B38_VOLUME = "5c77e869a990ba19efc1d89ee75bd7cd8b7726c13442152b93477e4b5dfbbb67"

# The native cache built for release 38 predates the unshipped USB/LED work.
# Copy only the transport files below into its private copy.
A38_CACHE = {
    ".config.set": "ace6ff4e5f8d4940fbe8b6941092cbe6d23dbf306dac51acbd71c1a4829274bd",
    "arch/arm64/boot/Image": "e21e01dedda36ef8db331d49d5d18db1c744bcf8397d9158a3172d9f4b6f0de4",
    "drivers/soc/mediatek/rg500l-thermal/rg500l-pmif.c":
        "8d7129d3ada5d4d7fe94cd874bd72750b5fff795e60b17eb2b3ec187db4834bc",
    "drivers/usb/mtu3/mtu3_plat.c": "cd04b74c07f0e3c5b7cd287cc5c853addc6ddc49075ec94cda253514ec338b4f",
    "drivers/usb/mtu3/mtu3_core.c": "b270184accfc03036e310cc29041ebc2244fdc2a178afe4a0e218ea728ec08f4",
    "drivers/phy/mediatek/phy-mtk-tphy.c": "c57efe8f40fdaf6572805a0546d3fceef8c4028c402405a3f61264955d90051b",
}
CCCI = (
    "ccmni/ccmni.c", "eccci/fsm/ccci_fsm.c", "eccci/fsm/ccci_fsm_internal.h",
    "eccci/hif/ccci_hif.c", "eccci/hif/ccci_hif_dpmaif.c", "eccci/hif/ccci_hif_dpmaif.h",
    "eccci/hif/dpmaif_arch.h", "eccci/hif/dpmaif_drv.c", "eccci/hif/dpmaif_drv.h",
    "eccci/hif/dpmaif_reg_v3.h", "eccci/inc/ccci_modem.h", "eccci/mt6890/ccci_config.h",
    "eccci/port/port_net.c", "eccci/mt6890/ccci_pmic_glue.c",
    "eccci/mt6890/md_sys1_platform.c", "pmic/include/mt6330/mtk_pmic_api_buck.h",
)


def peer_parts():
    parts = [[*row, index == 42] for index, row in enumerate(mtdpolicy.geometry())]
    require(parts[42][0] == "rootfs_b", "wrong B root index")
    return parts


def parts_header():
    return ('#define RG_ACTION "med-peer"\n#define RG_SLOT "b"\n#define RG_ACTIVE_ROOT 42\n'
            + mtdpolicy._rows(peer_parts()))


def _patch(directory, patch, *, member=None):
    data = patch.read_bytes()
    if member:
        # Reapply only the native per-file board delta when replacing an
        # overlay source. The rest of the prepared kernel already has it.
        header = f"--- a/{member}\n+++ b/{member}\n".encode()
        require(data.count(header) == 1, f"missing board patch for {member}")
        data = header + data.partition(header)[2].partition(b"\n--- a/")[0].rstrip(b"\n") + b"\n"
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "--no-backup-if-mismatch",
                    "-p1"], cwd=directory, input=data, check=True)


def _preinit(squash):
    with upgrade.memory(squash) as fd:
        require(root.read_file(fd, "etc/rg500l/release", 128) == RELEASE and
                root.read_file(fd, "etc/rg500l/model", 128) == abrelease.MODEL, "wrong B38 root")
        identity = root.read_file(fd, "etc/init.d/rg-identity", 8192)
    action = b'    action="ab-$slot"'
    seed = (b"    # The standard backup was restored into upper before this boot.\n"
            b"    [ -s /overlay/rg-ab/applied ]\n"
            b"    /rom/usr/sbin/rg-ab check-seed >/dev/null\n")
    require(identity.count(action) == identity.count(seed) == 1, "unexpected B38 identity service")
    identity = identity.replace(action, b'    action="med-peer"\n    [ "$slot" = b ]')
    identity = identity.replace(seed, b'    [ "$(cat /tmp/rg500l-med-peer)" = final-pending ]\n')
    template = PEER_INIT.read_bytes()
    require(template.count(b"@PEER_IDENTITY@") == 1 and template.count(b"@PEER_MODEM@") == 1,
            "missing peer service binding")
    modem = (HERE / "packages/rg500l-modem/files/usr/libexec/rg500l/modem").read_bytes()
    require(b"\nRG_PEER_MODEM\n" not in modem, "invalid modem heredoc delimiter")
    return template.replace(b"@PEER_IDENTITY@", identity.rstrip(b"\n")).replace(
        b"@PEER_MODEM@", modem.rstrip(b"\n"))


def _ramdisk(tmp, volume, preinit):
    table = ",".join(f'{{"{name}",{start},{size}}}' for name, start, size, _ in peer_parts())
    defines = (f'#define RG_SLOT "b"\n#define RG_SLOT_B 1\n#define RG_ACTION "{ACTION}"\n'
               f'#define RG_EXPECTED_MASK {MASK}\n#define RG_PARTS {{{table}}}\n'
               f'#define RG_RELEASE {json.dumps(RELEASE.decode("ascii"))}\n')
    source = tmp / "persistboot.c"
    shutil.copyfile(abbuild.NAND / source.name, source)
    _patch(tmp, PID1_PATCH)
    source.write_bytes(defines.encode() + source.read_bytes())
    digest = abbuild._compile(tmp, source, MASK, volume)
    return abbuild._archive(tmp, ubi.payload(volume), digest, preinit)


def _tree(tmp, base_dtb, kernel_digest, preinit_digest):
    dt = tmp / "peer.dtb"
    dt.write_bytes(base_dtb)
    chosen = "/chosen"
    nand = image.NAND_PATH

    def get(node, prop):
        return subprocess.check_output(["fdtget", "-t", "s", dt, node, prop], text=True).rstrip("\n")

    def put(node, prop, *values):
        subprocess.run(["fdtput", "-t", "s", dt, node, prop, *values], check=True)

    require(get(chosen, "rg500l,action") == "ab-b" and get(chosen, "rg500l,root-sha256") == B38_VOLUME,
            "wrong input B38 DT bindings")
    args = get(chosen, "bootargs").split()
    require([a for a in args if a.startswith("panic=")] == ["panic=8"], "unexpected B38 panic timeout")
    put(chosen, "bootargs", " ".join("panic=0" if a == "panic=8" else a for a in args))
    for key, value in (("action", ACTION), ("kernel-sha256", kernel_digest),
                       ("preinit-sha256", preinit_digest)):
        put(chosen, "rg500l," + key, value)
    put(chosen, "rg500l,med-trial")
    subprocess.run(["fdtput", "-d", dt, nand, "rg500l,ab-b"], check=True)
    put(nand, "rg500l,med-peer")
    # Every original read-only flag stays. Restore read-only on all of the
    # release B writer's additional partitions (the A slot and misc).
    for (name, start, _, was_writable), part in zip(
            mtdpolicy.release_policy("b", serial=38), peer_parts(), strict=True):
        if was_writable and not part[3]:
            put(f"{image.PARTITIONS_PATH}/partition@{start:x}", "read-only")
    return dt.read_bytes()


def _kernel(linux, ramdisk):
    for name, expected in A38_CACHE.items():
        require(fullimage.sha((linux / name).read_bytes()) == expected, f"changed A38 source cache: {name}")
    require((linux / ".vermagic").read_text().strip() == "659c371a2a90e852f2311ddc535b9aef",
            "wrong A38 kernel ABI")
    sources = [*(SOURCE / "drivers/misc/mediatek" / path for path in CCCI),
               SOURCE / "drivers/net/ethernet/mediatek/mt6890_med.c",
               SOURCE / "drivers/soc/mediatek/rg500l-med.c",
               *(SOURCE / "include/linux").glob("rg500l_med*.h")]
    for src in sources:
        shutil.copyfile(src, linux / src.relative_to(SOURCE))
    _patch(linux, HERE / "target/mt6890-ppe.diff", member="drivers/misc/mediatek/ccmni/ccmni.c")
    _patch(linux, TOP / "kernel/patches/986-med.patch")
    _patch(linux, PATCH)
    pmif = linux / "drivers/soc/mediatek/rg500l-thermal"
    for name in ("md-rails.h", "usb-rail.h"):
        shutil.copyfile(HERE / "pmif" / name, pmif / name)
    _patch(linux, HERE / "experiments/med-rails.patch")
    (linux / "drivers/mtd/nand/raw/rg500l-parts.h").write_text(parts_header())
    shutil.copyfile(linux / ".config.set", linux / ".config")
    image._initramfs_config(linux)
    subprocess.run(["scripts/config", "-e", "RG500L_MED", "-e", "RG500L_MED_TRIAL",
                    "-e", "RG500L_MED_PEER", "-d", "RG500L_MED_RESIDENT",
                    "-e", "REGULATOR", "--set-val", "PANIC_TIMEOUT", "0"], cwd=linux, check=True)
    (linux / image.INITRD).write_bytes(ramdisk)
    env = dict(os.environ, TOPDIR=str(image.TREE), TARGET_BUILD="1", SOURCE_DATE_EPOCH=str(fullimage.EPOCH))
    subprocess.run(["make", "-j" + os.environ.get("FW_JOBS", "8"), "-f", "Makefile", "-f",
                    HERE / "target/release.mk", f"LINUX_DIR={linux}", "rg-slot-kernel"],
                   cwd=image.TREE / "target/linux/mediatek", env=env, check=True)
    data = upgrade.read(linux / "arch/arm64/boot/Image", image.DT_ADDR - image.LOAD_ADDR)
    config = set(image.image_config(data))
    required = image.MED_TRIAL_CONFIG | image.USB_FFS | {
        "CONFIG_RG500L_MED=y", "CONFIG_RG500L_MED_PEER=y", "CONFIG_PANIC_TIMEOUT=0", "CONFIG_MEDIATEK_WATCHDOG=y",
        "CONFIG_REGULATOR=y",
        "CONFIG_INITRAMFS_FORCE=y", f'CONFIG_INITRAMFS_SOURCE="{image.INITRD}"',
    }
    require(required <= config and data.count(ramdisk) == 1 and image.MED_TRIAL_MARKER in data and
            b"RG-AB policy med-peer\n" in data, "peer kernel configuration, MTD policy or initramfs missing")
    return data


def build(linux, volume, base_dtb, output):
    """Build from an isolated copy of the native A38 cache and verified B38 inputs.

    Return Image, DTB, initramfs and preinit bytes. No device or signing access.
    """
    linux, output = Path(linux).resolve(), Path(output).resolve()
    require(linux != (image.kernel_dir() / "linux-6.18.67").resolve(), "private copy of A38 kernel required")
    require(fullimage.sha(base_dtb) == B38_DTB and fullimage.sha(volume) == B38_VOLUME,
            "verified release 38 B root and DTB required")
    targets = [output / name for name in ("Image", "med-peer.dtb", "initramfs.cpio.gz", "01_rg500l_peer")]
    require(output.is_dir() and all(not os.path.lexists(path) for path in targets), "fresh outputs required")
    with tempfile.TemporaryDirectory(dir=output) as name:
        tmp = Path(name)
        preinit = _preinit(ubi.payload(volume))
        ramdisk = _ramdisk(tmp, volume, preinit)
        kernel = _kernel(linux, ramdisk)
        dtb = _tree(tmp, base_dtb, fullimage.sha(kernel), fullimage.sha(preinit))
    artifacts = kernel, dtb, ramdisk, preinit
    for path, data in zip(targets, artifacts, strict=True):
        path.write_bytes(data)
    return artifacts
