"""Local source kit: keep data and relocations, remove the recovered code ranges.

The portable tree is private. It has no partition images, user overlay, bundled
device recovery archive or live USB dependency.
"""
import gzip
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import tarfile
import tempfile

from . import ROOT, board, editable, fixed, layout, mtk, phy13_boot, phy13_root, sourcekit, userspace
from . import firmware as fw
from . import rootfs as fs
from .rootfs import require

DATA = ROOT / "private/vendor"
PMT_SHA = "f6f2344b64485795eb303a0dea469686edcdff4aed5e61ae100434918601cf7f"
NAME = "rg500l-mt6890-local-source"
SDK = "openwrt-sdk-23.05.3-mediatek-filogic_gcc-12.3.0_musl.Linux-x86_64.tar.xz"
PAIRS_SHA = "d39643a649f6add82ee8c0ac26aee7c9bf9ae20ccb408fb2ded4c91dac7e7561"
LEGACY_DONE_SHA = "e5fe6c26b01c6849f2c29c30369cc4e132fe63b1742e5f9e5af0febbac9650ce"


def running_pairs(data):
    """Two detached certificate pairs from the verified A release, no image data."""
    require(len(data) == 3712 + 3680 and mtk.sha(data).hex() == PAIRS_SHA,
            "unexpected running A signatures")
    return data[:3712], data[3712:]


def partitions(base, before):
    if base != DATA:
        return layout.pmt(before / "mtd49")
    path = base / "partitions.json"
    require(fw.digest(path) == PMT_SHA, "wrong AB256 partition map")
    return json.loads(path.read_text())


def write_fragments(directory, rel, data, expected):
    groups, _ = fixed.code_layout(rel, data)
    expected[rel] = mtk.sha(data).hex()
    data = bytearray(data)
    for spans in groups:
        for a, b, _ in spans:
            data[a:b] = bytes(b-a)
    dest = directory / (rel + ".data")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return [fixed.source_name(rel, spans) for spans in groups]


def export_inputs(package, base, before, tree, tmp):
    from . import phy13
    phy13.verify(base, before, package, matched=True)
    vendor = tree / "private/vendor"
    vendor.mkdir(parents=True)
    for rel in [fw.OCPU / "root_ro.sig", fw.FACTORY / layout.SCATTER,
                *(fw.FACTORY / "download_agent" / n for n in fw.AGENT)]:
        dest = vendor / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base / rel, dest)
    (vendor/"partitions.json").write_text(json.dumps(partitions(base, before), indent=2))
    require(fw.digest(vendor/"partitions.json") == PMT_SHA, "unexpected PMT")
    boot = (package/layout.IMAGES["boot"]).read_bytes()
    table, stream, _ = board.kernel_info(boot)
    kernel = gzip.decompress(stream)
    identity = phy13_boot.embedded_id(boot)
    signature = ((base/"oem.sig").read_bytes() if base == DATA else
                 phy13_boot.oem_signature((base/"Backup/raw1").read_bytes()))
    phy13_boot.verify_signature(kernel, signature, identity)
    (tree/"private/phy13").mkdir()
    (tree/"private/phy13/chip-id").write_bytes(identity+b"\n")
    (vendor/"oem.sig").write_bytes(signature)
    (vendor/"table.header").write_bytes(table[:64])
    if base == DATA:
        cert = (base/"boot.cert").read_bytes()
    else:
        (_, _, cert), = mtk.segments(fw.template(base, "boot"), "boot")
    (vendor/"boot.cert").write_bytes(cert)
    (_, _, signed), = mtk.segments(boot, "boot")
    pairs = signed + (package/layout.IMAGES["rootfs_sig"]).read_bytes()
    if base == DATA:
        pairs = (base/"running.pairs").read_bytes()
    running_pairs(pairs)
    (vendor/"running.pairs").write_bytes(pairs)
    expected = {}
    sources = write_fragments(vendor/"sections", fixed.IMAGE, kernel, expected)
    sq = tmp / "source.sqfs"
    payload = fw.squash_payload((package/layout.IMAGES["rootfs"]).read_bytes())
    sq.write_bytes(payload)
    root = tmp / "root"
    fs.extract(sq, root)
    records = {}
    platform = editable.platform_files()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        mode = p.lstat().st_mode
        if p.is_symlink():
            records[rel] = [mode, "link", str(p.readlink())]
        elif p.is_dir():
            records[rel] = [mode, "dir"]
        elif rel in platform:
            records[rel] = [mode, "platform"]
        elif rel == phy13_root.DONE:
            records[rel] = [mode, "confirmation"]
        elif rel in userspace.PROGRAMS.values():
            records[rel] = [mode, "ipk"]
        elif rel == "usr/lib/libre.a" or editable.file_kind(p.read_bytes()) == "elf":
            records[rel] = [mode, "assembly"]
            sources.extend(write_fragments(vendor/"sections", rel, p.read_bytes(), expected))
        else:
            text = (rel != "usr/lib/opkg/status" and
                    editable.file_kind(p.read_bytes()) in ("script", "text"))
            records[rel] = [mode, "text" if text else "resource", fw.digest(p)]
            dest = (tree/"private/rootfs" if text else vendor/"resources")/rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
    require(len(expected) == 680, "incomplete fixed-layout sources")
    meta = dict(files=records, expected=expected, root_mode=stat.S_IMODE(root.stat().st_mode),
                epoch=struct.unpack_from("<I", payload, 8)[0])
    (vendor/"layout.json").write_text(json.dumps(meta, indent=1)+"\n")
    return sources


def check_texts(edits, meta):
    names = {k for k, row in meta["files"].items() if row[1] == "text"}
    paths = editable.text_inputs(edits)
    # An old Current checkout also includes the original confirmation.
    if phy13_root.DONE in paths:
        require(fw.digest(paths.pop(phy13_root.DONE)) in (LEGACY_DONE_SHA, fw.digest(phy13_root.TRIAL)),
                "edit files/phy13/zmtk_boot_done in the source tree")
    require(names == paths.keys(), "unexpected or missing editable files")


def materialize(temp, image, compiled, edits, identity):
    meta = json.loads((DATA/"layout.json").read_text())
    root = temp/"root"
    root.mkdir()
    platform = userspace.platform_payload(compiled, fs.PLATFORM)
    texts = edits if edits is not None else ROOT/"private/rootfs"
    if edits is not None:
        check_texts(edits, meta)
    changes = {}
    for rel, (mode, kind, *args) in meta["files"].items():
        p = root/rel
        require(not Path(rel).is_absolute() and ".." not in Path(rel).parts and
                p.parent.resolve() == p.parent and not p.is_symlink() and not p.exists(),
                "unsafe root path: "+rel)
        if kind == "link":
            p.symlink_to(args[0])
            continue
        if kind == "dir":
            p.mkdir()
        elif kind == "ipk":
            p.touch()
        elif kind == "platform":
            p.write_bytes(platform[rel])
        elif kind == "confirmation":
            p.write_bytes(phy13_root.TRIAL.read_bytes())
        elif kind == "assembly":
            shutil.copyfile(DATA/"sections"/(rel+".data"), p)
        else:
            require(kind in ("text", "resource"), rel)
            src = (texts if kind == "text" else DATA/"resources")/rel
            require(src.is_file() and not src.is_symlink() and
                    src.resolve().is_relative_to((texts if kind == "text" else DATA).resolve()), rel)
            data = src.read_bytes()
            if mtk.sha(data).hex() != args[0]:
                require(edits is not None and kind == "text" and
                        editable.file_kind(data) in ("text", "script"), "changed input: "+rel)
                changes[rel] = mtk.sha(data).hex()
            p.write_bytes(data)
        if kind != "dir":
            p.chmod(stat.S_IMODE(mode))
    for rel, (mode, kind, *_) in reversed(meta["files"].items()):
        if kind == "dir":
            (root/rel).chmod(stat.S_IMODE(mode))
    root.chmod(meta["root_mode"])
    programs = userspace.deploy(compiled, root, fresh=True)
    shutil.copyfile(DATA/"sections"/(fixed.IMAGE+".data"), image)
    assembly = fixed.compile_all(root, image, temp, compiled, expected=meta["expected"], custom=edits is not None)
    phy13_boot.verify_signature(image.read_bytes(), (DATA/"oem.sig").read_bytes(), identity)
    ubi, _, digest = fs.pack(root, bytes(8)+struct.pack("<I", meta["epoch"]), temp)
    return ubi, assembly, dict(compiled_files=programs, text_edits=changes, squashfs_sha256=digest,
                               copied_user_overlay=False, base="MT6890 vendor data and local sources")


def pack(package, *, mainline=False):
    from . import phy13, matched
    os.umask(0o077)
    matched.check_compiled()
    base = DATA if DATA.is_dir() else Path(os.environ.get("RG_INPUT", fw.DEFAULT)).resolve()
    out = ROOT/"private"/(NAME+("-mainline" if mainline else "")+".tar.gz")
    with tempfile.TemporaryDirectory(dir=fw.WORK) as folder:
        tmp = Path(folder)
        tree = tmp / NAME
        sources = export_inputs(package, base, phy13.BEFORE, tree, tmp)
        archive = tmp / out.name
        with tarfile.open(archive, "w:gz", compresslevel=3) as tar:
            for name in sourcekit.manifest():
                tar.add(ROOT/name, arcname=NAME+"/"+name, recursive=False)
            if mainline:
                from mainline import upstream, prepare
                upstream.verify()
                # Only the hash-locked upstream tree and download inputs. No SDK build
                # directory, local APK signing keys, device dumps or previous releases.
                tar.add(upstream.HERE / "openwrt", arcname=NAME+"/mainline/openwrt")
                for name, digest in prepare.entries().items():
                    path = prepare.WORK/name
                    prepare.check(path, digest)
                    tar.add(path, arcname=NAME+"/work/upstream/"+name, recursive=False)
            tar.add(tree/"private", arcname=NAME+"/private")
            for rel in sorted(sources):
                path = fixed.SOURCES / rel
                require(path.is_file() and path.resolve() == path, f"missing or unsafe source: {rel}")
                tar.add(path, arcname=NAME+"/"+path.relative_to(ROOT).as_posix(), recursive=False)
            # Linux x86_64 offline build dependencies, never personal signing keys.
            for name in ("work/reference.tar.gz", "work/"+SDK,
                         ".tools/usr/bin/mksquashfs", ".tools/usr/bin/unsquashfs", ".tools/usr/bin/ubinize"):
                path = ROOT/name
                if name.startswith("work/"):
                    require(path.is_file() and not path.is_symlink(), f"run make compile to cache {name}")
                if path.is_file() and not path.is_symlink():
                    tar.add(path, arcname=NAME+"/"+name, recursive=False)
        archive.replace(out)
    out.with_suffix(".gz.sha256").write_text(f"{fw.digest(out)}  {out.name}\n")
    print("Private source kit (device-bound, do not share):", out)


if __name__ == "__main__":
    import sys
    pack(Path(sys.argv[1]).resolve(), mainline="--mainline" in sys.argv[2:])
