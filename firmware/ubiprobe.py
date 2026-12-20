"""Exercise the A-slot UBI probe on nandsim and optionally build a signed lab pair.

Never connects to a module. The normal OpenWrt kernel and trial package are inputs.
"""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from kernel.mtk import require
from . import TOP, WORK, disk, image, install, mtdpolicy, nandprobe, persistcheck, ubi, upgrade

LAB = WORK / "ubi-probe"
SRC = nandprobe.SRC
PHASES = ("seed", "verify")
ROOT_LEBS = 24
ROOT_FIRST = 2
ROOT_END = ROOT_FIRST + ROOT_LEBS
INITRD = "usr/rg-ubi.cpio.gz"
NAND = "/nfi@11005000/nand@0"
PARTITIONS = NAND + "/partitions"
ENABLED = b"lab kernel: guarded rootfs_a UBI writes enabled"
RESIDENT_ENABLED = b"RG-RESIDENT factory MTD policy"

# Field-tested ppe-forward boot 24a6c84ce0c28f918fad541f07b3170728a05959ab83a9ccdf485068bce07c5e.
# Keep its accounting ABI and netfilter hooks together. Serials 8–12 predate PPE.
PPE_SERIAL = 13
PPE_PROPERTY = "rg500l,ppe-forward"
PPE_CONFIG = {"CONFIG_NF_CONNTRACK=m", "CONFIG_NF_FLOW_TABLE=m", "CONFIG_NF_FLOW_TABLE_INET=m",
              "CONFIG_NFT_FLOW_OFFLOAD=m", "CONFIG_BRIDGE=y"}
PPE_IMAGE_SHA256 = "6a9298a7e1ecf6cfe87bfbf68de10041811d9923f9405573f9477b0681751788"
PPE_SOURCE_SHA256 = "86f119232023388b141e44f9f1423fcdb6d0204501320bcd515fa126277ac416"
PPE_SOURCES = (
    "drivers/net/ethernet/mediatek/Makefile", "drivers/net/ethernet/mediatek/mtk_eth_soc.c",
    "drivers/net/ethernet/mediatek/mtk_eth_soc.h", "drivers/net/ethernet/mediatek/mt6890_ppe.c",
    "drivers/net/ethernet/mediatek/mt6890_foe.h", "drivers/net/ethernet/mediatek/mt6890_probe.h",
    "drivers/misc/mediatek/ccmni/ccmni.c", "include/linux/mt6890_ppe.h", "include/linux/skbuff.h",
    "include/net/netfilter/nf_conntrack.h", "net/netfilter/nf_conntrack_core.c",
    "net/netfilter/nf_flow_table_core.c", "net/netfilter/nf_flow_table_ip.c",
    "drivers/mtd/nand/raw/mtk_nand.c", "drivers/mtd/nand/ecc-mtk.c",
)
PPE_MODULE_SHA256 = {
    "nf_conntrack.ko": "30debe2bdfabff2999792d40fd2c033903d3bf31ce5522315bd0424d2c5a5b50",
    "nf_flow_table.ko": "957c1cd02d58d4dccb3fa914dfefd1eac2e73b9ad59868fdb77138a01f868f84",
}


def fixed_volume(raw):
    """The lab driver protects physical PEBs 2 through 25, even against UBI."""
    require(len(raw) == ROOT_END * ubi.PEB, "probe requires exactly 26 initial PEBs")
    volume = ubi.root_volume(raw, fresh=True)
    require(len(volume) == ROOT_LEBS * ubi.LEB, "probe requires a 24-LEB root")
    for index in range(ROOT_END):
        offset = index * ubi.PEB + ubi.PAGE
        expected = (ubi.LAYOUT, index) if index < ROOT_FIRST else (0, index - ROOT_FIRST)
        require(struct.unpack_from(">II", raw, offset + 8) == expected,
                f"unexpected physical mapping at PEB {index}")
    return volume


def verify_medium(stream, raw, volume):
    """Check the expanded A slot and pin the physical PEBs the driver protects."""
    report = persistcheck.verify_stream(stream, volume, initial=raw)
    require(stream.tell() == persistcheck.SIZE, "A snapshot read length changed")
    require(report["mapped_data_leb"] > 0, "no mapped configuration blocks")
    reference = memoryview(raw)
    require(len(reference) == ROOT_END * ubi.PEB, "unexpected installed A image length")
    stream.seek(ROOT_FIRST * ubi.PEB)
    for index in range(ROOT_FIRST, ROOT_END):
        start = index * ubi.PEB
        require(stream.read(ubi.PEB) == reference[start:start + ubi.PEB],
                f"signed root PEB {index} moved or changed")
    stream.seek(persistcheck.SIZE)
    return report


def tree(phase, *, policy=None, kernel_sha256=None):
    if phase == "resident":
        require(isinstance(kernel_sha256, str) and re.fullmatch("[0-9a-f]{64}", kernel_sha256),
                "expected a resident kernel digest")
        entries = mtdpolicy.validate(policy)
        selector = "rg500l,resident"
        chosen = f' rg500l,kernel-sha256 = "{kernel_sha256}";'
    else:
        require(phase in (*PHASES, "persistent"), "invalid UBI operation")
        require(policy is None and kernel_sha256 is None, "unexpected resident parameters")
        entries = [(*part, i == 29) for i, part in enumerate(mtdpolicy.geometry())]
        selector = "rg500l,ubi-test"
        chosen = ""

    # Override only the private DT. Both copies of AB256 must match the pin.
    board = image.BOARD
    table = upgrade.read(board.parent / "ab256.dtsi", 8192)
    require(hashlib.sha256(table).hexdigest() == mtdpolicy.AB256_SHA256, "unexpected AB256 table")
    source = board.read_text() + f"""
&{{/chosen}} {{ rg500l,action = "{phase}";{chosen} }};
&{{{NAND}}} {{ {selector}; }};
"""
    source += "".join(f"&{{{PARTITIONS}/partition@{start:x}}} {{ /delete-property/ read-only; }};\n"
                      for _, start, _, writable in entries if writable)
    with tempfile.TemporaryDirectory(dir=WORK) as directory:
        dtb = Path(directory) / "probe.dtb"
        subprocess.run(["dtc", "-q", "-i", board.parent, "-I", "dts", "-O", "dtb",
                        "-o", dtb, "-"], input=source.encode(), check=True)

        def fields(option, *args):
            return subprocess.check_output(["fdtget", *option, dtb, *args], text=True).splitlines()

        nodes = fields(["-l"], PARTITIONS)
        require(nodes == [f"partition@{row[1]:x}" for row in entries], "wrong partition order")
        require(fields(["-t", "s"], "/", "compatible")[0].split()[0] == "cyber,rg500l-eu-aa"
                and fields(["-t", "s"], "/chosen", "rg500l,action") == [phase],
                "unexpected board or phase")
        args, = fields(["-t", "s"], "/chosen", "bootargs")
        require(not any(arg.startswith(("ubi.", "mtdparts=", "rgtest=", "init=", "rdinit=",
                                        "bootslot=")) for arg in args.split()),
                "unsafe probe boot arguments")
        selectors = {p for p in fields(["-p"], NAND) if p.startswith("rg500l,")}
        require(selectors == {selector} and fields(["-t", "x"], NAND, selector) == [""],
                "wrong NAND selector")
        if phase == "resident":
            require(fields(["-t", "s"], "/chosen", "rg500l,kernel-sha256") == [kernel_sha256],
                    "wrong resident kernel digest")
        else:
            require("rg500l,kernel-sha256" not in fields(["-p"], "/chosen"),
                    "unexpected resident digest")
        paths = [PARTITIONS + "/" + node for node in nodes]
        labels = fields(["-t", "s"], *(arg for path in paths for arg in (path, "label")))
        regs = fields(["-t", "x"], *(arg for path in paths for arg in (path, "reg")))
        require(labels == [row[0] for row in entries]
                and regs == [f"{row[1]:x} {row[2]:x}" for row in entries], "wrong AB256 geometry")
        for index, path in enumerate(paths):
            props = fields(["-p"], path)
            require(("read-only" not in props) == entries[index][3], f"bad protection on mtd{index}")
        return image.nand_tree(dtb.read_bytes())


def toolchain():
    staging = image.TREE / "staging_dir"
    (cc,) = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(os.environ, STAGING_DIR=str(staging), ARCH="arm64", CROSS_COMPILE=str(cc)[:-3],
               LC_ALL="C", PATH=str(staging / "host/bin") + ":" + os.environ["PATH"],
               KBUILD_BUILD_USER="rg500l", KBUILD_BUILD_HOST="ubi-test", KBUILD_BUILD_VERSION="1",
               KBUILD_BUILD_TIMESTAMP="2026-12-14 00:00:00 UTC")
    return cc, env


def initramfs(folder, volume, *, simulated):
    cc, env = toolchain()
    user = image.TREE / "staging_dir/target-aarch64_cortex-a53_musl/usr"
    digest = hashlib.sha256(volume).hexdigest()
    init = folder / "init"
    subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os", "-static", "-s",
                    *(["-DSIMULATED"] if simulated else []), f'-DROOT_DIGEST="{digest}"',
                    f"-DROOT_BYTES={len(volume)}", "-I", user / "include", SRC / "ubiprobe.c",
                    "-L", user / "lib", "-lmbedcrypto", "-o", init], check=True, env=env)
    listing = folder / "init.list"
    listing.write_text("".join(f"dir /{name} 755 0 0\n" for name in ("dev", "proc", "sys", "data"))
                       + "nod /dev/console 600 0 0 c 5 1\n" + f"file /init {init} 755 0 0\n")
    archive = subprocess.check_output([disk.KERNEL / "usr/gen_init_cpio", "-t", "0", listing])
    require(digest.encode() in archive and archive.count(init.read_bytes()) == 1,
            "unexpected UBI probe initramfs")
    return gzip.compress(archive, mtime=0)


def _check_base(kernel):
    image.check_kernel(kernel)
    require(b"rg500l,radio-thermal-lab" not in kernel, "RAM-only MD thermal kernel cannot be used for NAND")
    require(image.RESTART_LAB not in kernel, "RAM-only normal restart kernel")
    require(image.SIM_PROPERTY not in kernel, "RAM-only SIM metadata kernel")
    require(image.USB3_LAB not in kernel, "RAM-only USB3 kernel cannot be used for NAND")
    config = set(image.image_config(kernel))
    required = {"CONFIG_INITRAMFS_FORCE=y", "CONFIG_WATCHDOG_SYSFS=y", "CONFIG_UBIFS_FS=y",
                "CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y", "CONFIG_WATCHDOG_OPEN_TIMEOUT=60",
                "CONFIG_MTD_UBI_BEB_LIMIT=20", f'CONFIG_INITRAMFS_SOURCE="{INITRD}"'}
    forbidden = {"CONFIG_MTD_CMDLINE_PARTS=y", "CONFIG_MTD_PARTITIONED_MASTER=y",
                 "CONFIG_MTD_UBI_FASTMAP=y", "CONFIG_MTD_NAND_NANDSIM=y", "CONFIG_CMDLINE_FORCE=y"}
    require(required <= config and not forbidden & config, "wrong lab kernel configuration")
    return config


def check_release_kernel(kernel, ramdisk, slot, *, serial=8, rollback=False):
    require(not rollback or serial == 8, "rollback is restricted to release 8")
    _check_boot(kernel, ramdisk, mtdpolicy.release_action(slot, rollback), serial=serial)


def check_bridge_kernel(kernel, ramdisk):
    _check_boot(kernel, ramdisk, "ab-bridge")


def _check_ppe(kernel, enabled):
    resident = PPE_PROPERTY.encode() + b"\0"
    if enabled:
        require(all(tag in kernel for tag in (resident, b"mt6890_ppe_xmit", b"mt6890_ppe_forget"))
                and not any(tag in kernel for tag in (b"rg500l,ppe-learn-lab", b"rg_ppe_probe_store",
                                                       b"rg_ppe_verify_show")),
                "expected resident PPE forwarding without the RAM probe")
    else:
        require(resident not in kernel and b"mt6890_ppe_xmit" not in kernel,
                "RAM-only PPE or resident PPE is not allowed in this NAND profile")


def _check_boot(kernel, ramdisk, action, *, serial=8):
    ppe = serial >= PPE_SERIAL and action in ("ab-a", "ab-b")
    _check_ppe(kernel, ppe)
    config = _check_base(kernel)
    features = image.USB_FFS | PPE_CONFIG if ppe else image.USB_FFS
    require(features <= config and ramdisk and kernel.count(ramdisk) == 1
            and kernel.count(b"RG-AB policy ") == 1
            and b"RG-AB policy " + action.encode() + b"\n" in kernel
            and not any(tag in kernel for tag in (ENABLED, RESIDENT_ENABLED,
                        b"RG-PEER read-only A and misc", image.ADB_LAB, image.FORWARD_LAB,
                        image.SIM_LAB, b"rg500l,ppe-learn-lab")),
            "wrong release kernel, NAND policy or initramfs")


def check_kernel(kernel, ramdisk, *, policy=None, peer=False):
    _check_ppe(kernel, False)
    _check_base(kernel)
    require(not peer or policy is not None, "missing B policy")
    if policy is not None:
        mtdpolicy.build_policy(policy, peer=peer)
    require(kernel.count(ramdisk) == 1 and (ENABLED in kernel) == (policy is None)
            and (b"RG-PEER read-only A and misc" in kernel) == peer
            and (RESIDENT_ENABLED in kernel) == (policy is not None and not peer),
            "wrong UBI driver or initramfs")


def load_pair(key, parts):
    """Rebuild the expected trusted init and DT before accepting either boot."""
    require(re.fullmatch("[0-9a-f]{64}", key), "expected a pinned UBI kernel digest")
    directory = LAB / key
    require(directory.resolve() == directory, "unsafe UBI pair path")
    volume = fixed_volume(parts[29])
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        ramdisk = initramfs(Path(temp), volume, simulated=False)
    pair = {}
    for phase in PHASES:
        path = directory / (phase + ".img")
        boot = upgrade.read(path, upgrade.LIMITS[upgrade.BOOT] - 1)
        kernel = image.validated(boot, tree(phase))
        require(hashlib.sha256(kernel).hexdigest() == key, "wrong UBI probe kernel")
        check_kernel(kernel, ramdisk)
        pair[phase] = boot
    return pair


def release_ppe_modules():
    """Supply the stripped flow and conntrack modules from the qualified OpenWrt root."""
    directory = image.kernel_dir().parent / "root-mediatek/lib/modules/6.18.67"
    modules = {}
    for name, pin in PPE_MODULE_SHA256.items():
        data = upgrade.read(directory / name, 1 << 20)
        require(hashlib.sha256(data).hexdigest() == pin, f"wrong qualified PPE module: {name}")
        modules[name] = data
    return modules


def _prepare_release_ppe(linux):
    # Check the private copy. A stale Image alone does not authenticate
    # subsequent edits to the Ethernet, netfilter or raw NAND sources.
    with upgrade.regular(linux / "arch/arm64/boot/Image", image.DT_ADDR - image.LOAD_ADDR) as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == PPE_IMAGE_SHA256,
                "need the field-tested tagged PPE forwarding kernel build")
    sources = hashlib.sha256()
    for name in PPE_SOURCES:
        raw = upgrade.read(linux / name, 512 << 10)
        sources.update(name.encode() + b"\0" + hashlib.sha256(raw).digest())
    require(sources.hexdigest() == PPE_SOURCE_SHA256, "qualified PPE kernel sources changed")
    driver = Path("drivers/net/ethernet/mediatek/mt6890_ppe.c")
    shutil.copyfile(TOP / "kernel/src" / driver, linux / driver)
    with (linux / driver.parent / "Makefile").open("a") as out:
        out.write("\nCFLAGS_mt6890_ppe.o += -DRG500L_PPE_RESIDENT=1\n")


def _ppe_environment(cc, env, source):
    # Use the exact OpenWrt cross command and Kbuild flags that produced the
    # qualified objects. Kbuild can then reuse all unaffected dependencies.
    target = source.parent.parent
    staging = image.TREE / "staging_dir"
    chain = cc.parents[1]
    maps = " ".join(f"-fmacro-prefix-map={path}={dest}" for path, dest in (
        (target, target.name), (staging / target.name, f"staging_dir/{target.name}"),
        (chain, f"staging_dir/{chain.name}")))
    return dict(env, CROSS_COMPILE="aarch64-openwrt-linux-musl-", PATH=f"{cc.parent}:{env['PATH']}",
                KCFLAGS=maps + " -fno-caller-saves", KAFLAGS=maps)


def _check_linked_modules(linux, env):
    # Rebuild these two against the resident config and apply the same final
    # packaging transform as OpenWrt. A vermagic match alone misses skb ABI changes.
    names = ["net/netfilter/" + name for name in PPE_MODULE_SHA256]
    deps = ("net/ipv4/netfilter/nf_defrag_ipv4.ko", "net/ipv6/netfilter/nf_defrag_ipv6.ko",
            "net/netfilter/nfnetlink.ko", "net/netfilter/nf_tables.ko")
    subprocess.run(["make", "-j" + os.environ.get("JOBS", "8"), *deps, *names],
                   cwd=linux, env=env, check=True)
    strip_env = dict(env, CROSS=env["CROSS_COMPILE"], NO_RENAME="1", KEEP_SYMBOLS="", KEEP_BUILD_ID="")
    for path in names:
        module = linux / path
        subprocess.run([image.TREE / "scripts/strip-kmod.sh", module], env=strip_env, check=True)
        require(hashlib.sha256(module.read_bytes()).hexdigest() == PPE_MODULE_SHA256[module.name],
                f"resident kernel and qualified module differ: {module.name}")


def refresh_resident_drivers(linux):
    """Refresh the power and modem drivers shared by the resident profiles."""
    for name in ("drivers/soc/mediatek/mtk-dvfsrc-mt6890.c",
                 "drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c",
                 "drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.h",
                 "drivers/misc/mediatek/eccci/port/port_cfg.c",
                 "drivers/misc/mediatek/eccci/port/port_rpc.c",
                 "drivers/misc/mediatek/eccci/port/port_proxy.c",
                 "drivers/misc/mediatek/eccci/mt6890/ap_md_reg_dump.c"):
        source = TOP / "kernel/src" / name
        target = linux / name
        require(target.resolve() == target and target.is_file(), f"bad kernel base: {name}")
        shutil.copyfile(source, target)
        # Invalidate a reused object even if the cached timestamp is in the future.
        target.with_suffix(".o").unlink(missing_ok=True)


def link_kernel(folder, ramdisk, *, policy=None, model_kernel=None, peer=False, dev_usb=False):
    """Build a private kernel with the matching NAND driver and initramfs."""
    return _link(folder, ramdisk, policy, model_kernel, peer, dev_usb, None)


def link_release_kernel(folder, ramdisk, model_kernel, slot, *, serial=8, rollback=False):
    require(not rollback or serial == 8, "rollback is restricted to release 8")
    action = mtdpolicy.release_action(slot, rollback)
    return _link(folder, ramdisk, None, model_kernel, False, True, action, serial=serial)


def link_bridge_kernel(folder, ramdisk, model_kernel):
    return _link(folder, ramdisk, None, model_kernel, False, True, "ab-bridge")


def _link(folder, ramdisk, policy, model_kernel, peer, dev_usb, action, *, serial=8):
    header = None
    patches = ["mt6880-pio.patch", "mt6880-ubi.patch"]
    if action:
        require(model_kernel is not None, "missing release baseline")
        header = mtdpolicy.boot_header(action, serial=serial)
        patches.extend(("mt6880-resident.patch", "mt6880-ab.patch"))
    elif policy is not None:
        header = mtdpolicy.header(policy, peer=peer)
        patches.append("mt6880-resident.patch")
        if peer:
            require(model_kernel is not None, "missing B baseline")
            patches.append("mt6880-peer.patch")
    ppe = serial >= PPE_SERIAL and action in ("ab-a", "ab-b")
    source = image.kernel_dir() / "linux-6.18.67" if ppe else disk.KERNEL
    linux = folder / "linux"
    subprocess.run(["cp", "-a", "--reflink=auto", source, linux], check=True)
    cc, env = toolchain()
    if ppe:
        env = _ppe_environment(cc, env, source)
        _prepare_release_ppe(linux)
    for patch in patches:
        subprocess.run(["patch", "-p1", "--batch", "--fuzz=0", "-i", SRC / patch],
                       cwd=linux, check=True)
    if header is not None:
        with (linux / "drivers/mtd/nand/raw/rg500l-parts.h").open("x") as stream:
            stream.write(header)
    if model_kernel is not None:
        require(header is not None, "model trial requires resident policy")
        config = image.image_config(model_kernel)
        if ppe:
            # Both commands are aliases of the same compiler. Keep the
            # compiler version check when matching the approved configuration.
            config = [line.replace('"aarch64-openwrt-linux-gcc ', '"aarch64-openwrt-linux-musl-gcc ')
                      if line.startswith("CONFIG_CC_VERSION_TEXT=") else line for line in config]
        if dev_usb:
            # Keep the approved model 6 rebuild unchanged.
            # USB_F_FS selects DMA_SHARED_BUFFER. With PAGE_POOL the
            # 6.18 NET_DEVMEM symbol is an implicit def_bool y.
            features = set(image.USB_FFS)
            if "CONFIG_PAGE_POOL=y" in config:
                features.add("CONFIG_NET_DEVMEM=y")
            disabled = {"# " + item[:-2] + " is not set" for item in features}
            config = [line for line in config if line not in disabled]
            config.extend(sorted(features.difference(config)))
        (linux / ".config").write_text("\n".join(config) + "\n")
        refresh_resident_drivers(linux)
    (linux / INITRD).write_bytes(ramdisk)
    nandprobe.configure_probe(linux, INITRD)
    for target in ("olddefconfig", "Image"):
        subprocess.run(["make", "-j" + os.environ.get("JOBS", "8"), target],
                       cwd=linux, env=env, check=True)
    kernel = (linux / "arch/arm64/boot/Image").read_bytes()
    if action:
        _check_boot(kernel, ramdisk, action, serial=serial)
    else:
        check_kernel(kernel, ramdisk, policy=policy, peer=peer)
    if model_kernel is not None:
        def settings(lines):
            return {line for line in lines if line.startswith("CONFIG_")
                    and not line.startswith("CONFIG_INITRAMFS_SOURCE=")}
        require(settings(image.image_config(kernel)) == settings(config),
                "model kernel configuration changed")
    if ppe:
        _check_linked_modules(linux, env)
    return kernel


def build(volume):
    with tempfile.TemporaryDirectory(dir=LAB) as temp:
        folder = Path(temp)
        ramdisk = initramfs(folder, volume, simulated=False)
        kernel = link_kernel(folder, ramdisk)
        key = hashlib.sha256(kernel).hexdigest()
        output = folder / "pair"
        output.mkdir()
        for phase in PHASES:
            dtb = tree(phase)
            boot = image.sign(kernel, dtb)
            require(image.validated(boot, dtb) == kernel, "UBI trial signature mismatch")
            (output / (phase + ".img")).write_bytes(boot)
        if not (LAB / key).exists():
            output.rename(LAB / key)
        return key


def simulate(raw, volume, *, seed=None):
    local = TOP / "work/qemu/usr"
    env = os.environ.copy()
    cmd = ["qemu-system-aarch64"]
    if (local / "bin/qemu-system-aarch64").exists():
        env["LD_LIBRARY_PATH"] = str(local / "lib")
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
    args = ("console=ttyAMA0 panic=2 nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
            "nandsim.overridesize=10 nandsim.bch=12 rgtest=")
    with tempfile.TemporaryDirectory(dir=LAB) as temp:
        folder = Path(temp)
        (folder / "initrd").write_bytes(initramfs(folder, volume, simulated=True))
        state = folder / "state"
        with state.open("x+b") as stream:
            if seed is None:
                stream.write(raw)
                for _ in range(ROOT_END, persistcheck.TOTAL_PEBS):
                    stream.write(persistcheck.ERASED_PEB)
            else:
                # Only expose a disposable copy to the guest.
                digest = hashlib.sha256()
                with upgrade.regular(seed, persistcheck.SIZE) as src:
                    for _ in range(persistcheck.TOTAL_PEBS):
                        block = src.read(ubi.PEB)
                        require(len(block) == ubi.PEB, "short seed snapshot")
                        digest.update(block)
                        stream.write(block)
                    require(not src.read(1), "long seed snapshot")
                stream.seek(0)
                verify_medium(stream, raw, volume)
            stream.write(volume)
        # A phase mix-up must be rejected before UBI can modify either volume.
        steps = (
            ("verify-empty", "verify", b"RG-UBI phase mismatch"),
            ("seed", "seed", None),
            ("seed-again", "seed", b"RG-UBI phase mismatch"),
            ("verify", "verify", None),
            ("corrupt", "verify", b"RG-UBI root mismatch"),
        )
        if seed is not None:
            steps = (("replay-seed", "verify", None),)
        for step, phase, rejection in steps:
            if step == "corrupt":
                with state.open("r+b") as stream:
                    stream.seek(ROOT_FIRST * ubi.PEB + 2 * ubi.PAGE)
                    require(stream.read(4) == b"hsqs", "missing physical root header")
                    stream.seek(-4, os.SEEK_CUR)
                    stream.write(b"i")
            result = subprocess.run(cmd + ["-machine", "virt,gic-version=3", "-cpu", "cortex-a55",
                "-m", "768", "-nodefaults", "-nographic", "-no-reboot", "-nic", "none",
                "-serial", "stdio", "-monitor", "none", "-kernel", nandprobe.SIM / "arch/arm64/boot/Image",
                "-initrd", "initrd", "-drive", "file=state,format=raw,if=none,id=flash",
                "-device", "virtio-blk-device,drive=flash", "-append", args + phase], cwd=folder, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=120, check=True)
            log = LAB / (step + ".log")
            output = result.stdout
            log.write_bytes(output)
            require(not re.search(rb"Kernel panic|\bOops:|UBI(?:FS)? error|ubi0 error|RG-NAND FAIL",
                                  output, re.I), f"unexpected kernel or NAND error: {log}")
            passed = re.findall(rb"RG-UBI (\w+) PASS\b", output)
            if rejection:
                require(rejection in output and b"RG-UBI FAIL" in output and not passed
                        and b"ubi0: attaching" not in output,
                        f"{step} not rejected before attach: {log}")
            else:
                require(passed == [phase.encode()] and b"RG-UBI FAIL" not in output
                        and b"ubi0: attached mtd0" in output, f"incomplete simulated {phase}: see {log}")
                with state.open("rb") as stream:
                    report = verify_medium(stream, raw, volume)
                    require(stream.read(len(volume) + 1) == volume, "modified reference")
                    print("PASS: protected root PEBs and", report["rootfs_data_leb"],
                          "rootfs_data LEBs", flush=True)
            print("PASS: simulated UBI", step, flush=True)
        if seed is not None:
            print("PASS: verified seed snapshot SHA256", digest.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", action="store_true", help="also sign two isolated lab boots")
    mode.add_argument("--verify", metavar="KERNEL_SHA256", help="only verify existing lab boots")
    mode.add_argument("--replay-seed", type=Path, help="verify a private copy of an expanded seed snapshot in QEMU")
    args = parser.parse_args()
    os.umask(0o077)
    LAB.mkdir(parents=True, exist_ok=True)
    parts = install.candidate(disk.OUTPUT)
    volume = fixed_volume(parts[29])
    key = args.verify
    if key is None:
        simulate(parts[29], volume, seed=args.replay_seed)
        if args.build:
            key = build(volume)
    if key is not None:
        load_pair(key, parts)
        print("PASS: verified isolated UBI probe pair", key)


if __name__ == "__main__":
    main()
