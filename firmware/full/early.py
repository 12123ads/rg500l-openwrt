"""Resident boot device tree and authenticated early userspace dependencies."""
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from kernel.mtk import require
from .. import TOP, WORK, image, mtdpolicy, ubi, ubiprobe, upgrade
from . import inputs


# Never derive include paths or addresses from an uploaded package.
BOARD_FILES = {
    "controls.dtsi": "912f0bbd8a10dc4e85fd8af079169f7da583636bdb6111ee982afc0913bd6374",
    "ports.dtsi": "763a6c3d8ba94ab391f5876ff01ab2dd18daa0da9be3dcf9735ed3982c63aa1a",
}


def resident_tree(key, volume, policy, *, peer=False):
    """Separate selectors and write masks for resident A and the offline B trial."""
    parts = mtdpolicy.build_policy(policy, peer=peer)
    action = "peer-trial" if peer else "resident"
    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key)
            and len(volume) == 24 * ubi.LEB
            and [i for i, part in enumerate(parts) if part[3]] == ([42] if peer else [3, 29]),
            "unexpected dual-slot trial policy")
    chosen = {"action": action, "kernel-sha256": key,
              "root-sha256": hashlib.sha256(volume).hexdigest(),
              "root-lebs": "24", "data-lebs": "916"}
    return _board_tree(chosen, parts)


def release_tree(key, volume, slot, *, serial, batch, preinit, rollback=False):
    from ..abrelease import marker
    identity = marker(serial, batch, slot).decode("ascii")
    require(isinstance(preinit, str) and re.fullmatch("[0-9a-f]{64}", preinit)
            and (not rollback or serial == 8), "invalid release boot binding")
    action = mtdpolicy.release_action(slot, rollback)
    count, remainder = divmod(len(volume), ubi.LEB)
    require(not remainder and 24 <= count <= 32, "invalid release root size")
    chosen = {"action": action, "kernel-sha256": key,
              "root-sha256": hashlib.sha256(volume).hexdigest(),
              "root-lebs": str(count), "data-lebs": str(940 - count),
              "release": identity.replace("\n", "\\n"), "preinit-sha256": preinit}
    return image.nand_tree(_board_tree(chosen, mtdpolicy.boot_policy(action, serial=serial),
                                       ppe=serial >= ubiprobe.PPE_SERIAL))


def bridge_tree(key):
    chosen = {"action": "ab-bridge", "kernel-sha256": key}
    return image.nand_tree(_board_tree(chosen, mtdpolicy.boot_policy("ab-bridge")))


def _board_tree(chosen, parts, *, ppe=False):
    action = chosen["action"]
    key = chosen["kernel-sha256"]
    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key), "invalid kernel digest")
    pins = {"rg500l.dts": "fc52e04b14bb37ea656a0b6e6a75a23573963f70c23ffca585611a5f9d4b4e27",
            "phy13.dtsi": "f7e5247be8abd94a67e9cd94166da67984fd2a6d6d8b99c0a7cc97b9efdf658a",
            "mt6890.dtsi": "653bdd7cb5b418e1651ef63e4e8e293c03cd33b1cc5a0f3fc54bfca360b4ae0d",
            "ab256.dtsi": mtdpolicy.AB256_SHA256}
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
            for filename in BOARD_FILES:
                src.write(f'\n/include/ "{filename}"\n')
            if ppe:
                src.write(f"\n&{{/ethernet@15100000}} {{ {ubiprobe.PPE_PROPERTY}; }};\n")
            src.write("\n&{/chosen} {\n")
            for key, value in chosen.items():
                src.write(f'    rg500l,{key} = "{value}";\n')
            src.write("};\n&{" + ubiprobe.NAND + "} { rg500l," + action + "; };\n")
            for _, start, _, writable in parts:
                if writable:
                    src.write(f"&{{{ubiprobe.PARTITIONS}/partition@{start:x}}} "
                              "{ /delete-property/ read-only; };\n")
        return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", "rg500l.dts"],
                                       cwd=tmp)


def _dependencies(squash, tmp, lines, *, clean=False):
    deps = ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1")
    hook = "lib/upgrade/platform.sh"
    with upgrade.memory(squash) as fd:
        entries = inputs._entries(fd, (*deps, "sbin/rgfull", hook, inputs.PROFILE, *inputs.TRIAL))
        require(not entries.keys() & {*inputs.TRIAL, inputs.PROFILE}, "trial or simulated root")
        inputs._file(entries, hook, maximum=inputs.MAX_HOOK)
        if clean:
            require("sbin/rgfull" not in entries, "legacy writer in clean image")
            expected = "ab61119f5fa71f971f5a14dcf33c14c1b58b3b4b3f7b2094c1a4943bb601b865"
        else:
            expected = "2554bef29186150bd53821b37f86442ee170c761660d47f18e27a10d970fefb6"
        require(hashlib.sha256(inputs._read(fd, hook, inputs.MAX_HOOK)).hexdigest() == expected,
                "unexpected upgrade hook")
        for name in (deps if clean else ("sbin/rgfull", *deps)):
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
