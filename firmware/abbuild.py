"""Build AB256 system images from one authenticated input set, offline only."""
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from kernel import mtk, pack
from kernel.mtk import require
from . import (HERE, WORK, abhealth, abmedia, abrelease as ar, abupdate, dual,
               fullimage, image, install as device, native, ubi, ubiprobe, upgrade)
from .full import early, install

NAND = HERE / "nand"


def _unit(backup):
    # This identity comes from the authenticated same-unit B, not a connected device.
    from kernel import trial
    path = backup / "mtd40"
    raw = upgrade.read(path, pack.BOOT_SIZE)
    require(len(raw) == pack.BOOT_SIZE and fullimage.sha(raw[:6407808]) == trial.B_BOOT,
            "wrong reference B")
    ids = re.findall(rb" androidboot[.]chipid=0x([0-9a-f]{32})\x00", mtk.boot_tree(raw))
    require(len(ids) == 1, "missing unique device binding")
    return fullimage.sha(ids[0])


def headers(folder, pins, refs, backup, pin=None):
    (folder / "abparts.h").write_bytes(ar.header(pins))
    (folder / "abrefs.h").write_text(abhealth.header(*refs))
    constants = f'#define AB_UNIT_SHA256 "{_unit(backup)}"\n'
    if pin is not None:
        require(re.fullmatch("[a-f0-9]{64}", pin), "invalid bootstrap release")
        constants += f'#define AB_RELEASE_PIN "{pin}"\n'
    (folder / "abunit.h").write_text(constants)


def program(folder, name, sources, *, flags=(), libs=()):
    cc, env = ubiprobe.toolchain()
    usr = image.TREE / "staging_dir" / install.TARGET / "usr"
    target = folder / name
    require(not os.path.lexists(target), "new binary required")
    subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s",
                    "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
                    "-I", folder, "-I", NAND, "-I", usr / "include", *flags,
                    *(NAND / src for src in sources), "-L", usr / "lib", *libs,
                    "-lmbedcrypto", "-o", target], env=env, check=True, timeout=120)
    binary = upgrade.read(target, 4 << 20)
    require(binary[:6] == b"\x7fELF\x02\x01" and binary[18:20] == b"\xb7\0", "wrong target ABI")
    return binary


def _boot(folder, old, slot, volume, serial, batch, *, rollback=False):
    folder.mkdir(mode=0o700)
    rd = dual.release_initramfs(folder, ubi.payload(volume), volume, slot, rollback=rollback)
    kernel = ubiprobe.link_release_kernel(folder, rd, old, slot, serial=serial, rollback=rollback)
    key = fullimage.sha(kernel)
    pre = fullimage.sha(upgrade.read(folder / "preinit", 32768))
    tree = early.release_tree(key, volume, slot, serial=serial, batch=batch, preinit=pre,
                              rollback=rollback)
    image.nand_tree(tree)
    image.check_adb(kernel, tree)
    boot = image.sign(kernel, tree)
    require(image.validated(boot, tree) == kernel, "release boot signature mismatch")
    return boot, key, pre


def manager(folder, main, *, flags=(), sources=()):
    fdt, = (image.TREE / "build_dir/host").glob("u-boot-*/scripts/dtc/libfdt")
    parts = (main, "abmanifest.c", "abinner.c", "abmedia.c", *sources,
             fdt / "fdt.c", fdt / "fdt_ro.c", fdt / "fdt_check.c")
    return program(folder, "rg-ab", parts, flags=("-I", fdt, *flags), libs=("-lz",))


def cross_check(directory, public, pin, pins, data):
    """Exercise the target verifier against the just-inspected files."""
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        (tmp / "abparts.h").write_bytes(ar.header(pins))
        manager(tmp, "abverify.c", flags=(f'-DAB_TEST_USIGN="{upgrade.USIGN}"',))
        observed = subprocess.check_output(["qemu-aarch64", tmp / "rg-ab", directory, pin, public],
                                           timeout=90)
        require(observed == f'AB256 verified {data["serial"]} {data["batch"]} {pin}\n'.encode(),
                "device release verification disagreed")


RUNTIME = ("abtxn.c", "abboard.c", "abio.c", "abcache.c", "abarchive.c", "abinput.c", "abflow.c")


def scripts():
    return {
        "etc/init.d/rg-ab": (upgrade.read(native.SRC / "rg-ab", 8192), 0o755),
        "lib/rg500l/ab-config": (upgrade.read(native.SRC / "ab-config", 65536), 0o700),
        "lib/rg500l/ab-config-data": (upgrade.read(native.SRC / "ab-config-data", 65536), 0o700),
        "lib/rg500l/download-check": (upgrade.read(native.SRC / "ab-download", 8192), 0o700),
    }


def programs(folder):
    return scripts() | {"usr/sbin/rg-ab": (manager(folder, "abmanager.c", sources=RUNTIME), 0o700)}


def assemble(folder, old, squash, public, serial, batch, shadow, pins, refs, backup):
    headers(folder, pins, refs, backup)
    daemon = native.procd(folder)
    extras = programs(folder)
    roots = []
    for slot in "ab":
        stage = folder / ("root-" + slot)
        stage.mkdir(mode=0o700)
        roots.append(native.build_release_root(stage, squash, public, daemon, slot, serial, batch,
                                               shadow, extras=extras))
    count, _ = ar.sizes(*(len(r) for r in roots))
    candidates = []
    for slot, root in zip("ab", roots, strict=True):
        template, volume = abmedia.template(root, slot, count)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            boot, key, pre = _boot(Path(tmp) / slot, old, slot, volume, serial, batch)
        bundle = abupdate.Bundle(slot, template.media, template.signature, boot)
        candidates.append(ar.Candidate(bundle, key, pre, volume))
    return tuple(candidates)


def inspect(bundle, public, expected, desc, pins, extra=None):
    """No script or compiler input is taken from an unverified image."""
    slot = bundle.slot
    volume = abmedia.validate(bundle)
    require(desc["root_sha256"] == fullimage.sha(volume) and
            desc["root_lebs"] * ubi.LEB == len(volume), "wrong logical root")
    number, batch, _ = expected.decode("ascii").splitlines()
    serial = int(number)
    tree = early.release_tree(desc["kernel"], volume, slot, serial=serial, batch=batch,
                              preinit=desc["preinit"])
    image.nand_tree(tree)
    kernel = image.validated(bundle.boot, tree)
    key = fullimage.sha(kernel)
    require(key == desc["kernel"], "kernel differs from receipt")
    image.check_adb(kernel, tree)
    squash = ubi.payload(volume)
    with upgrade.memory(squash) as fd:
        shadow = native.check_release_root(fd, public, expected)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        rd = dual.release_initramfs(tmp, squash, volume, slot)
        ubiprobe.check_release_kernel(kernel, rd, slot, serial=serial)
        pre = fullimage.sha(upgrade.read(tmp / "preinit", 32768))
    item = ar.Candidate(bundle, key, pre, volume)
    require(item.description(pins, extra) == desc, "wrong signed component descriptions")
    return item, shadow


def bridge_rd(folder, helper):
    init = folder / "init"
    install.put(init, helper, 0o700)
    listing = folder / "init.list"
    listing.write_text("dir /dev 755 0 0\ndir /proc 755 0 0\ndir /sys 755 0 0\n"
                       "dir /tmp 700 0 0\nnod /dev/console 600 0 0 c 5 1\n"
                       f"file /init {init} 700 0 0\n")
    gen = image.kernel_dir() / "linux-6.18.67/usr/gen_init_cpio"
    return gzip.compress(subprocess.check_output([gen, "-t", "0", listing]), mtime=0)


def bridge_program(src, a, boot, rollback):
    with (src / "abunit.h").open("a") as stream:
        for label, blob, size in (("BRIDGE_BOOT", boot, pack.BOOT_SIZE),
                                  ("ROLLBACK_BOOT", rollback, pack.BOOT_SIZE),
                                  ("NORMAL_BOOT", a.bundle.boot, pack.BOOT_SIZE),
                                  ("NORMAL_SIG", a.bundle.signature, 1 << 20)):
            stream.write(f'#define AB_{label}_SHA256 "{device.padded_digest(blob, size)}"\n')
        stream.write(f'#define AB_NORMAL_ROOT_SHA256 "{fullimage.sha(a.volume)}"\n')
        stream.write(f'#define AB_NORMAL_LEBS {len(a.volume) // ubi.LEB}\n')
    return program(src, "abbridge", ("abbridge.c", "abmanifest.c"))


def bootstrap(folder, old, pair, refs, public, secret, pin, pins, backup, batch):
    src = folder / "special"
    src.mkdir(mode=0o700)
    headers(src, pins, refs, backup, pin)
    bridge = ("abbridge.c", "abmanifest.c")
    init = program(src, "abinit", bridge, flags=("-DAB_BRIDGE_INIT",))
    rd = bridge_rd(src, init)
    kernel = ubiprobe.link_bridge_kernel(src, rd, old)
    k = fullimage.sha(kernel)
    tree = early.bridge_tree(k)
    boot = image.sign(kernel, tree)
    require(image.validated(boot, tree) == kernel, "wrong bridge boot")
    rollback, key, pre = _boot(folder / "rollback", old, "a", pair[0].volume, 8, batch,
                               rollback=True)
    helper = bridge_program(src, pair[0], boot, rollback)
    extras = {"bridge.img": boot, "rollback.img": rollback, "abbridge": helper}
    record = dict(board=upgrade.BOARD, format="rg500l-ab256-bootstrap-v1", release=pin,
                  bridge_kernel=k, rollback_kernel=key, rollback_preinit=pre,
                  files={name: fullimage.sha(value) for name, value in extras.items()})
    msg = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    sig = upgrade.sign(msg, secret)
    upgrade.check_signature(msg, sig, public)
    out = folder / "bootstrap"
    out.mkdir(mode=0o700)
    for name, content in {**extras, "manifest.json": msg, "manifest.sig": sig}.items():
        install.put(out / name, content, 0o600)
