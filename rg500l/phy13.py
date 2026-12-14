"""RG500L-EU AB256. Build or check the three A-slot images, never access USB."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from . import INPUTS, ROOT, layout, mtk, phy13_boot, phy13_root, release, vendor
from . import firmware as fw
from .rootfs import PAGE, require

NAME = "RG500L-EU_OpenWrt_23.05.3_AB256_PHY13_A"
TARGETS = {key + "_a": layout.IMAGES[key] for key in ("boot", "rootfs_sig", "rootfs")}
RUNNING_ZIP = "c3cd470198fbe47bb43592b1fbd079cbc46455fa94509a184a7e641933173ab3"
# Original ZIP local DOS timestamps. Do not depend on the build host's timezone.
RUNNING_TIMES = {
    name: (2026, 12, 13, 23, 56, sec)
    for sec, names in [(16, (layout.SCATTER, *fw.AGENT)), (18, (TARGETS["boot_a"],)),
                       (22, ("SHA256SUMS", TARGETS["rootfs_a"], TARGETS["rootfs_sig_a"]))]
    for name in names
}
BEFORE = ROOT / "private/phy13/before"
# Existing workspaces may still keep the readback in the old location.
if not BEFORE.exists() and (fw.WORK / "phy13/before").is_dir():
    BEFORE = fw.WORK / "phy13/before"


def scatter(base, before):
    tree = ET.fromstring(layout.render(base / fw.FACTORY / layout.SCATTER))
    diff = layout.compare(layout.validate(tree), vendor.partitions(base, before))
    require(not diff, f"AB256 PMT mismatch: {diff}")
    for row in tree.findall("./storage_type/partition_index"):
        part = row.findtext("partition_name")
        if part not in TARGETS:
            row.find("file_name").text = "NONE"
            row.find("is_download").text = "false"
            row.find("is_upgradable").text = "false"
    return ET.tostring(tree, encoding="utf-8", xml_declaration=True, short_empty_elements=False) + b"\n"


def verify(base, before, pkg, *, matched=False, identity=None, expected=None):
    files = set(TARGETS.values()) | {layout.SCATTER}
    for name in fw.AGENT:
        path = Path("download_agent") / name
        files.add(path.as_posix())
        require(fw.digest(pkg / path) == fw.digest(base / fw.FACTORY / path), name)
    require(set(release.listing(pkg)) == files, "unexpected package inventory")
    require((pkg / "SHA256SUMS").read_text() == release.checksums(pkg), "checksums")
    xml = (pkg / layout.SCATTER).read_bytes()
    require(xml == scatter(base, before), "scatter mismatch")
    rows = ET.fromstring(xml).findall("./storage_type/partition_index")
    for flag in ("is_download", "is_upgradable"):
        selected = {r.findtext("partition_name"): r.findtext("file_name")
                    for r in rows if r.findtext(flag) == "true"}
        require(selected == TARGETS, flag)
    partitions = vendor.partitions(base, before)
    for part, name in TARGETS.items():
        size = (pkg / name).stat().st_size
        require(0 < size < fw.LIMIT and mtk.align(size, PAGE) <= partitions[part][1], part)
    kernel = phy13_boot.verify((pkg / TARGETS["boot_a"]).read_bytes(), before, base,
                                matched=matched, identity=identity)
    ubi = (pkg / TARGETS["rootfs_a"]).read_bytes()
    mtk.check_pair((pkg / TARGETS["rootfs_sig_a"]).read_bytes(), fw.squash_payload(ubi), b"")
    if matched and expected is None:
        from .matched import compare, fingerprints
        compare(fingerprints((pkg / TARGETS["boot_a"]).read_bytes(), ubi, kernel))
    phy13_root.verify(ubi, before, kernel=kernel, expected=expected)
    print("PASS: AB256 PMT, A-only scatter, signed boot, UBI and rootfs signature")


def build(base, before, tmp, stage, *, matched=False, identity=None, edits=None, pairs=None):
    pkg = stage / (NAME + ("_Matched_Custom" if edits is not None else "_Matched") if matched else NAME)
    (pkg / "download_agent").mkdir(parents=True)
    for name in fw.AGENT:
        path = Path("download_agent") / name
        shutil.copyfile(base / fw.FACTORY / path, pkg / path)
    (pkg / layout.SCATTER).write_bytes(scatter(base, before))
    if matched:
        from .matched import build as source_build
        boot, image = source_build(base, tmp, stage, identity, edits=edits,
                                   signature=pairs[0] if pairs else None)
    else:
        (tmp/"boot").mkdir()
        (tmp/"rootfs").mkdir()
        boot = phy13_boot.build(base, before, tmp/"boot")
        image = phy13_root.build(base, before, tmp/"rootfs")
    (pkg / layout.IMAGES["boot"]).write_bytes(boot)
    (pkg / layout.IMAGES["rootfs"]).write_bytes(image)
    payload = fw.squash_payload(image)
    if pairs:
        sig = pairs[1]
        mtk.check_pair(sig, payload, b"")
    else:
        sig = mtk.TestSigner(fw.KEYS).sign_pair((base / fw.OCPU / "root_ro.sig").read_bytes(), payload)
    (pkg / TARGETS["rootfs_sig_a"]).write_bytes(sig)
    (pkg / "SHA256SUMS").write_text(release.checksums(pkg))
    return pkg


def publish(stage, pkg, exact):
    release.archive(stage, pkg, timestamps=RUNNING_TIMES if exact else None)
    digest = fw.digest(stage / (pkg.name + ".zip"))
    if exact:
        require(digest == RUNNING_ZIP, f"running ZIP mismatch: {digest}")
        print("PASS: complete ZIP identical to the signed running A release")
    dest = release.ARTIFACTS / digest[:16]
    if not dest.exists():
        stage.rename(dest)
        return dest
    # A repeated exact build may encounter the original ZIP or a previous build.
    # Keep any existing image only after comparing it with the fresh result.
    require(exact and dest.is_dir() and not dest.is_symlink(), "release exists")
    existing = dest/pkg.name
    if existing.exists():
        require(existing.is_dir() and not existing.is_symlink(), "unsafe package directory")
        require(set(release.listing(existing)) <= set(release.listing(pkg)),
                "unexpected files in existing package")
    paths = list(stage.rglob("*"))
    for src in paths:
        rel = src.relative_to(stage)
        path = dest/rel
        require(not path.is_symlink(), f"unsafe release path: {rel}")
        if not path.exists():
            continue
        if src.is_dir():
            require(path.is_dir(), f"unexpected file: {rel}")
        elif rel.parts[0] == pkg.name or src.name.endswith((".zip", ".zip.sha256")):
            require(path.is_file() and fw.digest(path) == fw.digest(src), f"release conflict: {rel}")
    for src in sorted(paths):
        rel = src.relative_to(stage)
        path = dest/rel
        if src.is_dir():
            path.mkdir(exist_ok=True)
        elif not path.exists() or rel.parts[0] in ("inventory", "build.json", "mt6890.config", "compile.sha256"):
            src.replace(path)
    return dest


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matched", action="store_true", help="use the kernel paired with the Backup modules")
    parser.add_argument("--devinfo", type=argparse.FileType("rb"),
                        help="MT6890 mtk-devinfo0 nvmem input (use - for stdin)")
    parser.add_argument("--custom", type=Path, help="local editable rootfs text directory")
    parser.add_argument("--before", type=Path, default=BEFORE)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--spft", type=Path, action="append", default=[])
    args = parser.parse_args()
    if args.devinfo and not args.matched:
        parser.error("--devinfo requires --matched")
    if args.custom and (not args.matched or args.verify):
        parser.error("--custom requires a matched build")
    identity = phy13_boot.chip_id(args.devinfo.read(801)) if args.devinfo else None
    if args.matched and not args.verify and identity is None:
        local = ROOT / "private/phy13/chip-id"
        if not local.is_file():
            parser.error("set DEVINFO to the 800-byte MT6890 nvmem file")
        identity = local.read_bytes().strip()
    base = Path(os.environ.get("RG_INPUT", fw.DEFAULT)).resolve()
    before = args.before.resolve()
    fw.WORK.mkdir(exist_ok=True)
    inputs = json.loads(INPUTS.read_text())
    if args.matched and vendor.DATA.is_dir():
        base = vendor.DATA
    paths = [fw.OCPU / "root_ro.sig", *(fw.FACTORY / "download_agent" / name for name in fw.AGENT)]
    if base != vendor.DATA:
        paths.append(fw.OCPU / layout.SIGNED["boot"])
    for path in paths:
        require(fw.digest(base / path) == inputs[str(path)], f"source changed: {path}")
    if args.verify:
        verify(base, before, args.verify, matched=args.matched, identity=identity)
        return
    release.ARTIFACTS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=fw.WORK, prefix="phy13-") as folder:
        tmp = Path(folder)
        stage = tmp / "release"
        pairs = None
        if args.matched and not args.custom and base == vendor.DATA:
            pairs = vendor.running_pairs((base/"running.pairs").read_bytes())
        pkg = build(base, before, tmp, stage, matched=args.matched, identity=identity,
                    edits=args.custom, pairs=pairs)
        expected = None
        if args.custom:
            from .rootfs import contents
            expected = contents(tmp / "check")
        verify(base, before, pkg, matched=args.matched, identity=identity, expected=expected)
        for app in args.spft:
            subprocess.run([ROOT / "scripts/preflight.sh", pkg, app, "download"], check=True)
        dest = publish(stage, pkg, pairs is not None)
        print("Release:", dest / pkg.name)
        print((dest / (pkg.name + ".zip.sha256")).read_text())


if __name__ == "__main__":
    main()
