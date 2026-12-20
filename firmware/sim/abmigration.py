"""Audit the field serial 9 B against a signed serial 10 OTA in a diskless QEMU guest.

The legacy source set must reproduce the entire manager in the signed B root.
Pass --legacy-nand if the historical source is in a separate checkout. No
private signing key, device transport, control writer or mutable NAND is used.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel import mtk
from kernel.mtk import require
from firmware import HERE, TOP, WORK, abbuild, abhealth, abrelease as ar, image, ubi, upgrade
from firmware.full import inputs

FIELD_PIN = "101ae81f43f68b43f68ed81a16628906d8ceb3f38ef5c8d8ccda314113fd1452"
SOURCE_REV = "6069ee270ae2d7a361f8ba7ef5f8e8aadedc3d32"
SOURCE_SET = "3c91bbf069b1b2d2a6f2732cbda29c755a0f55008da911a0cc5472592bb45eea"
CORE = ("abmanifest.c", "abinner.c", "abmedia.c")
RUNTIME = ("abtxn.c", "abboard.c", "abio.c", "abcache.c", "abflow.c")
SOURCES = ("abmanager.c", *CORE, *RUNTIME, "abinner.h", "abmanifest.h", "abmedia.h",
           "abruntime.h", "abtxn.h", "slotio.h", "abverify.c")
ROM = ("usr/sbin/rg-ab", "sbin/sysupgrade", "usr/bin/usign", "bin/busybox",
       "lib/libc.so", "lib/libgcc_s.so.1", "lib/libubox.so.20261127", "etc/rg500l/maintenance.pub")


def frozen_sources(folder, legacy_nand):
    digest = hashlib.sha256()
    for name in sorted(SOURCES):
        if legacy_nand is None:
            data = subprocess.check_output(["git", "show", f"{SOURCE_REV}:firmware/nand/{name}"],
                                           cwd=TOP, timeout=10)
        else:
            data = upgrade.read(legacy_nand / name, 128 << 10)
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
        (folder / name).write_bytes(data)
    require(digest.hexdigest() == SOURCE_SET, "source set differs from the field build")


def verifiers(folder, legacy_nand, manager, target_manager, package, resident, backup):
    old, new = folder / "v1", folder / "v2"
    old.mkdir()
    new.mkdir()
    frozen_sources(old, legacy_nand)
    pins = ar.pins_from_backup(backup)
    refs = abhealth.references(package, resident, backup)
    abbuild.headers(old, pins, refs, backup)
    # The v1 struct ends after sha256. Generate the v1 C initializer from
    # exactly the same authenticated 13 whole-partition pins as the issuer.
    rows = ["static const struct ab_region ab_expected[2][16] = {"]
    for slot in "ab":
        rows.append("{")
        rows.extend('    {{ {mtd}, {offset}, {capacity}, {length}, "{name}", "{label}", '
                    '"{sha256}" }},'.format(**row) for row in ar.regions(slot, pins))
        rows.append("},")
    (old / "abparts.h").write_text("\n".join([*rows, "};", ""]))
    fdt, = (image.TREE / "build_dir/host").glob("u-boot-*/scripts/dtc/libfdt")
    lib = [fdt / name for name in ("fdt.c", "fdt_ro.c", "fdt_check.c")]
    def link(name, sources):
        return abbuild.program(old, name, [*sources, *lib], flags=("-I", fdt), libs=("-lz",))
    built = link("field", [old / n for n in ("abmanager.c", *CORE, *RUNTIME)])
    require(built == manager, "reconstructed v1 manager differs from the signed field executable")
    link("legacy", [HERE / "sim/abmigration-probe.c", old / "abmanifest.c", old / "abmedia.c"])
    abbuild.headers(new, pins, refs, backup)
    built = abbuild.manager(new, "abmanager.c", sources=abbuild.RUNTIME)
    require(built == target_manager, "current sources differ from the signed serial 10 manager")
    (new / "rg-ab").unlink()
    abbuild.manager(new, HERE / "sim/abmigration-current.c", sources=("abtxn.c",))
    return old / "legacy", new / "rg-ab"


def field_image(source, data, slot, region):
    row = data["slots"][slot]["regions"][region]
    payload = ar._read(source / slot / row["name"], row["length"])
    require(hashlib.sha256(payload).hexdigest() == row["sha256"], "changed signed field image")
    return payload


def guest(folder, linux, files, directories):
    listing = [f"dir /{p} 700 0 0" for p in sorted(directories)]
    listing += ["slink /bin /rom/bin 777 0 0", "slink /lib /rom/lib 777 0 0",
                "slink /rom/bin/sh busybox 777 0 0", "slink /rom/lib/ld-musl-aarch64.so.1 libc.so 777 0 0",
                "nod /dev/console 600 0 0 c 5 1", "nod /dev/null 666 0 0 c 1 3"]
    for name, path, mode in files:
        require(not any(c.isspace() for c in str(path)), "gen_init_cpio requires space-free paths")
        listing.append(f"file /{name} {path} {mode} 0 0")
    (folder / "list").write_text("\n".join(listing) + "\n")
    ramdisk = folder / "rd"
    with ramdisk.open("xb") as out, gzip.GzipFile(fileobj=out, mode="wb", compresslevel=1,
                                                mtime=0) as stream:
        with subprocess.Popen([linux / "usr/gen_init_cpio", "-t", "0", folder / "list"],
                              stdout=subprocess.PIPE) as cpio:
            shutil.copyfileobj(cpio.stdout, stream, 1 << 20)
            require(cpio.wait() == 0, "initramfs generation failed")
    local = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = os.environ.copy()
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
            "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
            "-cpu", "cortex-a55", "-m", "2048", "-kernel", linux / "arch/arm64/boot/Image",
            "-initrd", ramdisk, "-append", "rdinit=/init console=ttyAMA0 panic=1 loglevel=3"]
    output = subprocess.check_output(cmd, env=env, stdin=subprocess.DEVNULL,
                                     stderr=subprocess.STDOUT, timeout=180).replace(b"\r", b"")
    lines = output.decode(errors="replace").splitlines()
    require(lines.count("ABMIGRATION PASS") == 1 and "ABMIGRATION STOP" not in lines and
            b"Kernel panic" not in output, "migration guest failed: " + "\n".join(lines[-20:]))
    return [line for line in lines if line.startswith(("ABMIGRATION ", "AB256 verified "))]


def add_release(files, directories, dest, source, manifest):
    directories.update((dest, dest + "/a", dest + "/b"))
    names = ["manifest.json", "manifest.sig", *(name for name, _ in ar._files(manifest))]
    if manifest["format"] == ar.FORMAT_V2:
        names.append("vendor_info")
        if any(name.startswith("payload/") for name in names):
            directories.add(dest + "/payload")
    files.extend((dest + "/" + name, source / name, "600") for name in names)


def rehearse(opts, folder):
    nine = ar.verify_archived(opts.field, opts.public, FIELD_PIN, opts.backup)
    require(nine["serial"] == 9, "wrong field release")
    # Freeze the exact OTA used for both its wire-file and expanded-directory tests.
    archive = folder / "ten.ota"
    with upgrade.regular(opts.ota, ar.OTA_LIMIT) as src, archive.open("xb") as dest:
        ar._transfer(src, dest, os.fstat(src.fileno()).st_size)
        require(not src.read(1), "OTA grew during snapshot")
    with ar._release_tree(archive, opts.public, opts.pin) as (tree, (_, _, signed, _)):
        require(signed["serial"] == 10 and signed["format"] == ar.FORMAT_V2, "expected serial 10 v2")
        ten, pair = ar.verify(tree, opts.public, opts.pin, opts.backup, previous=(opts.field, FIELD_PIN))
        files = [("init", HERE / "sim/abmigration-check", "700"), ("ten.ota", archive, "600")]
        dirs = {"dev", "proc", "sys", "tmp", "tmp/rg-ab", "rom", "rom/bin", "rom/lib", "rom/sbin",
                "rom/etc", "rom/etc/rg500l", "rom/usr", "rom/usr/bin", "rom/usr/sbin"}
        add_release(files, dirs, "nine", opts.field, nine)
        add_release(files, dirs, "tmp/rg-ab/incoming", tree, ten)
        volume = ubi.root_volume(field_image(opts.field, nine, "b", 14))
        with upgrade.memory(ubi.payload(volume)) as fd:
            index = inputs._entries(fd, ROM)
            for name in ROM:
                size = inputs._file(index, name, maximum=4 << 20)
                path = folder / Path(name).name
                path.write_bytes(inputs._read(fd, name, size))
                files.append(("rom/" + name, path, "755" if index[name][0][3] == "x" else "444"))
        manager = (folder / "rg-ab").read_bytes()
        with upgrade.memory(ubi.payload(pair[1].volume)) as fd:
            target_manager = inputs._read(fd, "usr/sbin/rg-ab", 4 << 20)
        legacy, current = verifiers(folder, opts.legacy_nand, manager, target_manager,
                                    opts.package, opts.resident, opts.backup)
        files.extend((("legacy", legacy, "700"), ("current", current, "700")))
        for generation, pin in (("nine", FIELD_PIN), ("ten", opts.pin)):
            path = folder / (generation + ".pin")
            path.write_text(pin + "\n")
            files.append((path.name, path, "400"))
        for candidate in pair:
            slot = candidate.bundle.slot
            for generation, boot in (("nine", field_image(opts.field, nine, slot, 12)),
                                     ("ten", candidate.bundle.boot)):
                path = folder / f"{generation}-{slot}.dtb"
                path.write_bytes(mtk.boot_tree(boot))
                files.append((path.name, path, "400"))
        checks = guest(folder, opts.linux, files, dirs)
    for manifest, pin in ((nine, FIELD_PIN), (ten, opts.pin)):
        require(f"AB256 verified {manifest['serial']} {manifest['batch']} {pin}" in checks,
                "missing complete release verification in guest")
    return dict(source=FIELD_PIN, target=opts.pin, field_manager=hashlib.sha256(manager).hexdigest(),
                target_manager=hashlib.sha256(target_manager).hexdigest(), legacy_sources=SOURCE_SET,
                checks=checks)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("field", "ota", "public", "backup", "package", "resident"):
        parser.add_argument(name, type=lambda p: Path(p).absolute())
    parser.add_argument("pin", help="independent serial 10 manifest SHA256")
    parser.add_argument("--legacy-nand", type=lambda p: Path(p).absolute(),
                        help="frozen serial 9 firmware/nand sources (default: pinned Git object)")
    parser.add_argument("--linux", type=lambda p: Path(p).absolute(), default=WORK / "sim/cycle")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="abmigration-") as name:
        report = rehearse(opts, Path(name))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
