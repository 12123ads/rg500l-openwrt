"""Build the physical fixed-A DTB and the authenticated early userspace."""
import gzip
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from kernel.mtk import require
from .. import TOP, WORK, fullimage, image, mtdpolicy, root, ubi, ubiprobe, upgrade
from . import inputs


def _binding(layout, volume, bridge):
    require(type(bridge) is bool and layout == fullimage.load_layout(), "physical layout required")
    r, d = layout.capacity(len(volume))
    require(len(volume) == r * ubi.LEB, "expected whole logical root LEBs")
    ubi.payload(volume)
    return r, d, hashlib.sha256(volume).hexdigest()


# Releases up to v2 and the private v1 migration use the original DT exactly.
# Never derive include paths or addresses from an uploaded package.
BOARD_FILES = {
    "controls.dtsi": "912f0bbd8a10dc4e85fd8af079169f7da583636bdb6111ee982afc0913bd6374",
    "ports.dtsi": "763a6c3d8ba94ab391f5876ff01ab2dd18daa0da9be3dcf9735ed3982c63aa1a",
}


def tree(layout, kernel_sha256: str, volume: bytes, *, bridge=False, model=None) -> bytes:
    r, d, digest = _binding(layout, volume, bridge)
    require(isinstance(kernel_sha256, str) and re.fullmatch("[0-9a-f]{64}", kernel_sha256),
            "invalid kernel digest")
    chosen = {"action": "aonly-bridge" if bridge else "aonly",
              "kernel-sha256": kernel_sha256, "layout-sha256": layout.digest,
              "root-sha256": digest, "root-lebs": str(r), "data-lebs": str(d)}
    board = model is not None and model.mode == "generic" and model.version >= 3
    require(not (board and bridge), "model cannot be a transition boot")
    return _tree(chosen, board, "aonly", layout.parts)


def resident_tree(key, volume, policy):
    """Use the model DT with a separate resident selector, never fixed-A admission."""
    parts = mtdpolicy.validate(policy)
    require(re.fullmatch("[0-9a-f]{64}", key) and len(volume) == 24 * ubi.LEB
            and [i for i, part in enumerate(parts) if part[3]] == [3, 29],
            "unexpected dual-slot trial policy")
    chosen = {"action": "resident", "kernel-sha256": key,
              "root-sha256": hashlib.sha256(volume).hexdigest(),
              "root-lebs": "24", "data-lebs": "916"}
    return _tree(chosen, True, "resident", parts)


def _tree(chosen, board, selector, parts):
    pins = {"rg500l.dts": "fc52e04b14bb37ea656a0b6e6a75a23573963f70c23ffca585611a5f9d4b4e27",
            "phy13.dtsi": "f7e5247be8abd94a67e9cd94166da67984fd2a6d6d8b99c0a7cc97b9efdf658a",
            "mt6890.dtsi": "653bdd7cb5b418e1651ef63e4e8e293c03cd33b1cc5a0f3fc54bfca360b4ae0d",
            "ab256.dtsi": mtdpolicy.AB256_SHA256}
    if board:
        pins.update(BOARD_FILES)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        for path, pin in pins.items():
            raw = upgrade.read(TOP / "kernel" / path, 4 << 20)
            require(hashlib.sha256(raw).hexdigest() == pin, "unexpected board source")
            if path == "phy13.dtsi":
                raw = raw.replace(b'"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"',
                                  b'"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"')
            if path == "rg500l.dts":
                raw = raw.replace(b" ubi.mtd=28 ubi.block=0,0", b"")
            (tmp / path).write_bytes(raw)
        with (tmp / "rg500l.dts").open("a") as src:
            if board:
                for filename in BOARD_FILES:
                    src.write(f'\n/include/ "{filename}"\n')
            src.write("\n&{/chosen} {\n")
            for key, value in chosen.items():
                src.write(f'    rg500l,{key} = "{value}";\n')
            src.write("};\n&{" + ubiprobe.NAND + "} { rg500l," + selector + "; };\n")
            for _, start, _, writable in parts:
                if writable:
                    src.write(f"&{{{ubiprobe.PARTITIONS}/partition@{start:x}}} "
                              "{ /delete-property/ read-only; };\n")
        return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", "rg500l.dts"],
                                       cwd=tmp)


def _dependencies(squash, tmp, lines):
    deps = ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1")
    hook = "lib/upgrade/platform.sh"
    with upgrade.memory(squash) as fd:
        entries = inputs._entries(fd, (*deps, "sbin/rgfull", hook, inputs.PROFILE, *inputs.TRIAL))
        require(not entries.keys() & {*inputs.TRIAL, inputs.PROFILE}, "trial or simulated root")
        inputs._file(entries, hook, maximum=inputs.MAX_HOOK)
        require(inputs._read(fd, hook, inputs.MAX_HOOK) ==
                upgrade.read(Path(__file__).with_name("platform.sh"), inputs.MAX_HOOK),
                "unexpected upgrade hook")
        for name in ("sbin/rgfull", *deps):
            size = inputs._file(entries, name, executable=not name.startswith("lib/"),
                                maximum=inputs.MAX_BINARY)
            data = inputs._read(fd, name, size)
            require(len(data) == size and data.startswith(b"\x7fELF\x02\x01")
                    and data[18:20] == b"\xb7\0", "expected ARM64 ELF")
            if name == "sbin/rgfull":
                continue
            local = tmp / Path(name).name
            local.write_bytes(data)
            lines.append(f"file /{name} {local} 755 0 0")


def initramfs(volume: bytes, squash: bytes, layout, *, bridge=False) -> bytes:
    r, d, digest = _binding(layout, volume, bridge)
    require(root.aligned_squash(squash) == squash, "unaligned production SquashFS")
    require(bridge or (layout.capacity(len(squash))[0] == r and volume.startswith(squash)),
            "wrong production NAND root")
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        lines = [f"dir /{p} 755 0 0" for p in ("dev", "proc", "sys", "data", "new", "bin", "lib")]
        lines += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
                  "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
        _dependencies(squash, tmp, lines)
        if bridge:
            (tmp / "bridge.squashfs").write_bytes(squash)
            lines.append(f"file /bridge.squashfs {tmp}/bridge.squashfs 400 0 0")
        (tmp / "layout.h").write_text(layout.header() + "#define RG_SIMULATED 0\n")
        source = upgrade.read(ubiprobe.SRC / "persistboot.c", 128 << 10)
        require(hashlib.sha256(source).hexdigest() ==
                "1fc9ebf54c752f8c65a32d3f4bac0fee2fe0b1154ac5a4732c7c9fa784821064",
                "unexpected persistent boot source")
        original = tmp / "original.c"
        original.write_bytes(source)
        patched = tmp / "persistboot.c"
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-o", patched,
                        original, ubiprobe.SRC / "persistboot-aonly.patch"], cwd=tmp, check=True)
        cc, env = ubiprobe.toolchain()
        sdk = image.TREE / "staging_dir/target-aarch64_cortex-a53_musl/usr"
        subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os", "-static", "-s",
                        "-DRG_AONLY", *(["-DRG_BRIDGE"] if bridge else []),
                        f'-DROOT_DIGEST="{digest}"', f"-DROOT_BYTES={len(volume)}",
                        f"-DRG_DATA_LEBS={d}", f"-DRG_UBI_BYTES={layout.parts[layout.ubi_index][2]}",
                        "-I", tmp, "-I", sdk / "include", "-I", ubiprobe.SRC, patched,
                        "-L", sdk / "lib", "-lmbedcrypto", "-o", tmp / "init"], env=env, check=True)
        listing = tmp / "init.list"
        listing.write_text("\n".join(lines) + "\n")
        gen = image.kernel_dir() / "linux-6.18.67/usr/gen_init_cpio"
        archive = subprocess.check_output([gen, "-t", "0", listing])
        return gzip.compress(archive, mtime=0)
