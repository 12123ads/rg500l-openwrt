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
from . import HERE, WORK, abmedia, abrelease as ar, abtools, adb, disk, fullimage, image, mtdpolicy, root, ubi, upgrade

NAND = HERE / "nand"


def _unit(backup):
    # This identity comes from the authenticated same-unit B, not a connected device.
    path = backup / "mtd40"
    raw = upgrade.read(path, pack.BOOT_SIZE)
    require(len(raw) == pack.BOOT_SIZE and fullimage.sha(raw[:6407808]) == fullimage.B_BOOT,
            "wrong reference B")
    ids = re.findall(rb" androidboot[.]chipid=0x([0-9a-f]{32})\x00", mtk.boot_tree(raw))
    require(len(ids) == 1, "missing unique device binding")
    return fullimage.sha(ids[0])


def headers(folder, pins, backup):
    (folder / "abparts.h").write_bytes(ar.header(pins))
    lines = ["static const struct region { const char *name, *offset, *size; } regions[50] = {"]
    for name, start, size in mtdpolicy.geometry():
        lines.append(f'    {{"{name}", "{start}", "{size}"}},')
    (folder / "abrefs.h").write_text("\n".join([*lines, "};", ""]))
    (folder / "abunit.h").write_text(f'#define AB_UNIT_SHA256 "{_unit(backup)}"\n')


def program(folder, name, sources, *, flags=(), libs=()):
    cc, env = image.toolchain()
    usr = image.TREE / "staging_dir" / image.TARGET / "usr"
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


def _boot(folder, slot, volume, serial, batch):
    folder.mkdir(mode=0o700)
    rd = release_initramfs(folder, ubi.payload(volume), volume, slot, serial=serial)
    kernel = image.kernel(folder, rd, slot, serial, ppe=True)
    key = fullimage.sha(kernel)
    pre = fullimage.sha(upgrade.read(folder / "preinit", 32768))
    tree = image.release_tree(key, volume, slot, serial=serial, batch=batch, preinit=pre)
    image.check_adb(kernel, tree)
    boot = image.sign(kernel, tree)
    require(image.validated(boot, tree) == kernel, "release boot signature mismatch")
    return boot, key, pre


def manager(folder, main, *, flags=(), sources=()):
    fdt, = (image.TREE / "build_dir/host").glob("u-boot-*/scripts/dtc/libfdt")
    parts = (main, "abmanifest.c", "abinner.c", "abprofile.c", "abmedia.c", *sources,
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
        "etc/init.d/rg-ab": (upgrade.read((HERE / "files") / "etc/init.d/rg-ab", 8192), 0o755),
        "lib/rg500l/download-check": (upgrade.read((HERE / "files") / "lib/rg500l/download-check", 8192), 0o700),
    }


def programs(folder):
    return scripts() | {"usr/sbin/rg-ab": (manager(folder, "abmanager.c", sources=RUNTIME), 0o700)}


def assemble(folder, public, serial, batch, pins, backup):
    headers(folder, pins, backup)
    extras = programs(folder) | abtools.files()
    roots = [disk.build_root(folder / slot, public, ar.marker(serial, batch, slot), extras) for slot in "ab"]
    count, _ = ar.sizes(*(len(r) for r in roots))
    candidates = []
    for slot, root in zip("ab", roots, strict=True):
        template, volume = abmedia.template(root, slot, count)
        boot, key, pre = _boot(folder / ("boot-" + slot), slot, volume, serial, batch)
        bundle = abmedia.Bundle(slot, template.media, template.signature, boot)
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
    tree = mtk.boot_tree(bundle.boot)
    kernel = image.validated(bundle.boot, tree)
    med = image.check_release_tree(tree, desc["kernel"], volume, slot, serial=serial,
                                   batch=batch, preinit=desc["preinit"])
    key = fullimage.sha(kernel)
    require(key == desc["kernel"], "kernel differs from receipt")
    image.check_adb(kernel, tree)
    squash = ubi.payload(volume)
    rd = image.release_ramdisk(kernel)
    image.check_release_kernel(kernel, rd, slot, serial=serial, ppe=True, med=med)
    dependencies = ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1")
    members = adb.members(gzip.decompress(rd), ("init", "resident-preinit", *dependencies),
                          links={"lib/ld-musl-aarch64.so.1": b"libc.so"})
    pre = fullimage.sha(members["resident-preinit"])
    abtools.arm64(members["init"])
    require(desc["root_sha256"].encode() in members["init"] and expected + b"\0" in members["init"],
            "wrong PID1 root or release binding")
    require(pre == desc["preinit"], "wrong signed preinit binding")
    with upgrade.memory(squash) as fd:
        shadow = disk.check_signed_root(fd, public, expected)
        entries = root.entries(fd, dependencies)
        for name in dependencies:
            size = root.regular_file(entries, name, executable=name == "bin/busybox", maximum=16 << 20)
            require(name in members and len(members[name]) == size and
                    members[name] == root.read_file(fd, name, size), "changed early userspace dependency: " + name)
            abtools.arm64(members[name])
    item = ar.Candidate(bundle, key, pre, volume, med)
    require(item.description(pins, extra) == desc, "wrong signed component descriptions")
    return item, shadow



HOOK = "lib/preinit/02_default_set_state"


def release_initramfs(tmp, squash, volume, slot, *, serial, med=None):

    if med is None:
        med = image.med_resident(serial)
    image.check_med_mode(serial, med)
    require(24 * ubi.LEB <= len(volume) <= 32 * ubi.LEB and not len(volume) % ubi.LEB
            and volume.startswith(squash) and len(ubi.payload(volume)) <= len(squash),
            "invalid release root")
    require(type(serial) is int and serial >= 10, "release boot requires a v2 serial")
    with upgrade.memory(squash) as fd:
        original = root.read_file(fd, HOOK, 8192)
        require("etc/rg500l/peer" not in root.entries(fd, ("etc/rg500l/peer",))
                and root.read_file(fd, "etc/rg500l/model", 128) == ar.MODEL,
                "unexpected release model")
        release = root.read_file(fd, "etc/rg500l/release", 128)
        release_serial, batch, _ = release.decode("ascii").splitlines()
        require(release == ar.marker(int(release_serial), batch, slot), "wrong release marker")
    require(int(release_serial) == serial, "release serial differs from the signed marker")
    tmp = tmp.resolve()
    source, mask = persistboot_source(tmp, slot, serial, med, release)
    digest = _compile(tmp, source, mask, volume)
    hook = upgrade.read(NAND / "01_rg500l_ab", 16384)
    hook = hook.replace(b"@SLOT@", slot.encode()).replace(b"@ACTION@", mtdpolicy.release_action(slot).encode())
    return _archive(tmp, squash, digest, hook + b"\n" + original)


def persistboot_source(tmp, slot, serial, med, release):
    action = mtdpolicy.release_action(slot)
    parts = mtdpolicy.release_policy(slot, serial=serial)
    mask = mtdpolicy.mask(parts)

    table = ",".join(f'{{"{name}",{start},{size}}}' for name, start, size, _ in parts)
    defines = (f'#define RG_SLOT "{slot}"\n#define RG_SLOT_B {int(slot == "b")}\n'
               f'#define RG_ACTION "{action}"\n'
               f'#define RG_EXPECTED_MASK {mask}\n#define RG_PARTS {{{table}}}\n'
               f'#define RG_RELEASE {json.dumps(release.decode("ascii"))}\n')
    source = tmp / "persistboot.c"
    source.write_bytes(defines.encode() + (NAND / "persistboot.c").read_bytes())
    if med:
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "--no-backup-if-mismatch",
                        "-p1", "-i", NAND / "persistboot-med.patch"], cwd=tmp, check=True)
    return source, mask


def _compile(tmp, source, mask, volume):
    cc, env = image.toolchain()
    usr = image.TREE / "staging_dir" / image.TARGET / "usr"
    digest = fullimage.sha(volume)
    subprocess.run([cc, "-std=gnu11", "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                    "-DRG_AB_PID1", "-DRESIDENT", f"-DRESIDENT_WRITABLE_MASK={mask}",
                    f'-DROOT_DIGEST="{digest}"', f"-DROOT_BYTES={len(volume)}",
                    "-I", usr / "include", "-I", NAND, source,
                    "-o", tmp / "init"], env=env, check=True)
    return digest


def _archive(tmp, squash, digest, preinit):
    (tmp / "preinit").write_bytes(preinit)
    subprocess.run(["sh", "-n", tmp / "preinit"], check=True)
    lines = [f"dir /{p} 755 0 0" for p in ("dev", "proc", "sys", "data", "new", "bin", "lib")]
    lines += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
              f"file /resident-preinit {tmp}/preinit 444 0 0",
              "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
    _dependencies(squash, tmp, lines)
    listing = tmp / "init.list"
    listing.write_text("\n".join(lines) + "\n")
    gen = image.kernel_dir() / "linux-6.18.67/usr/gen_init_cpio"
    archive = subprocess.check_output([gen, "-t", "0", listing])
    require(archive.count(preinit) == 1 and digest.encode() in archive and
            b"RG-OVERLAY verified resident" in archive, "resident init mismatch")
    return gzip.compress(archive, mtime=0)


def _dependencies(squash, tmp, lines):
    deps = ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1")
    hook = "lib/upgrade/platform.sh"
    with upgrade.memory(squash) as fd:
        names = ("sbin/rgfull", "etc/rg500l-trial", "lib/preinit/01_rg500l_trial", "etc/rg500l-test-version")
        entries = root.entries(fd, (*deps, hook, *names))
        require(not entries.keys() & set(names), "trial writer or marker in release root")
        root.regular_file(entries, hook, maximum=1 << 20)
        require(root.read_file(fd, hook, 1 << 20) == upgrade.read(HERE / "files" / hook, 1 << 20),
                "unexpected upgrade hook")
        for name in deps:
            size = root.regular_file(entries, name, executable=not name.startswith("lib/"), maximum=16 << 20)
            data = root.read_file(fd, name, size)
            require(len(data) == size, "truncated early userspace dependency")
            abtools.arm64(data)
            local = tmp / Path(name).name
            local.write_bytes(data)
            lines.append(f"file /{name} {local} 755 0 0")
