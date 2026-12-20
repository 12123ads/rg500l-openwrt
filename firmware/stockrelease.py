"""Offline device-bound stock 6.18.55 A-trial bundle. Never access a device."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from kernel import mtk, pack
from kernel.mtk import require
from . import HERE, PRIVATE, TOP, WORK, abrelease, mtdpolicy
from . import stock618, stockboot, stockmedia, stockmedia_sim, stockroot, stocktrial, ubi, upgrade
from .full import inputs
from .sim.expanded import LINUX

FORMAT = "rg500l-stock618-trial-v1"
FILES = {"boot.img": (27, pack.BOOT_SIZE), "root_ro.sig": (28, 3680),
         "root.ubi": (29, ubi.ROOT_LIMIT)}
CAPTURE = WORK / "stock618-migration/identity"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _json(path):
    return json.loads(upgrade.read(path, 65536), object_pairs_hook=abrelease._unique)


def _put(path, data):
    with path.open("xb") as stream:
        stream.write(data)
    path.chmod(0o600)


def _manifest(data):
    require(isinstance(data, dict) and data.get("format") == FORMAT
            and data.get("slot") == "a" and data.get("kernel") == "6.18.55",
            "wrong stock trial format, slot or kernel")
    require(data.get("ota_sha256") == stock618.OTA_SHA256, "wrong stock OTA")
    require(type(data.get("diagnostic_boot", False)) is bool, "invalid diagnostic mode")
    source = data.get("source", {})
    require(isinstance(source, dict) and source.get("serial") == 15
            and source.get("slot") == "b" and isinstance(source.get("batch"), str)
            and re.fullmatch(r"[0-9a-f]{32}", source["batch"]) is not None,
            "wrong source release")
    marker = f"15\n{source['batch']}\nb\n".encode()
    require(source.get("release_sha256") == _sha(marker), "source marker mismatch")
    files = data.get("files", {})
    require(isinstance(files, dict) and set(files) == set(FILES), "wrong stock file set")
    for name, (mtd, limit) in FILES.items():
        entry = files[name]
        require(isinstance(entry, dict) and entry.get("mtd") == mtd
                and type(entry.get("bytes")) is int and 0 < entry["bytes"] <= limit
                and type(entry.get("write_bytes")) is int
                and 0 < entry["write_bytes"] <= entry["bytes"]
                and isinstance(entry.get("sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) is not None,
                "invalid stock file: " + name)
        if name == "root.ubi":
            require(entry["bytes"] == ubi.ROOT_LIMIT and entry["write_bytes"] % ubi.PEB == 0,
                    "invalid complete stock medium")
        else:
            require(entry["write_bytes"] == entry["bytes"], "invalid write length: " + name)
    geometry = data.get("geometry", {})
    require(isinstance(geometry, dict) and geometry.get("bad_blocks") == 0
            and type(geometry.get("root_lebs")) is int
            and type(geometry.get("data_lebs")) is int
            and geometry["root_lebs"] > 0 and geometry["data_lebs"] >= 128
            and geometry["root_lebs"] + geometry["data_lebs"] == 940,
            "invalid clean AB256 geometry")
    hardware = data.get("hardware", {})
    require(isinstance(hardware, dict) and
            all(isinstance(hardware.get(k), str) and re.fullmatch(r"[0-9a-f]{64}", hardware[k])
                for k in ("devinfo_sha256", "raw1_signature_sha256", "identity_sha256")),
            "invalid hardware binding")
    return data


def _verify(directory, source, *, kernel_addr=stockboot.KERNEL_ADDR):
    directory = upgrade.directory(Path(directory).absolute())
    manifest = _manifest(_json(directory / "manifest.json"))
    data = {}
    for name, (_, limit) in FILES.items():
        value = upgrade.read(directory / name, limit)
        entry = manifest["files"][name]
        require(len(value) == entry["bytes"] and _sha(value) == entry["sha256"],
                "changed stock file: " + name)
        data[name] = value
    media = data["root.ubi"]
    end = manifest["files"]["root.ubi"]["write_bytes"]
    view = memoryview(media)
    require(all(view[pos:pos + ubi.PEB] == stockmedia.ERASED_PEB
                for pos in range(end, len(view), ubi.PEB)),
            "non-erased data beyond write prefix")
    require(view[end - ubi.PEB:end] != stockmedia.ERASED_PEB, "nonminimal write prefix")
    volume = ubi.root_volume(view[:end])
    squash = ubi.payload(volume)
    root = stockmedia.Root("a", squash, data["root_ro.sig"])
    report = stockmedia.check(media, root)
    geometry = manifest["geometry"]
    require((report.root_lebs, report.data_lebs) ==
            (geometry["root_lebs"], geometry["data_lebs"]), "media geometry mismatch")

    boot = data["boot.img"]
    require(len(boot) > pack.PAGE and boot[:8] == b"ANDROID!", "invalid stock boot")
    size = mtk.u32(boot, 8)
    kernel = boot[pack.PAGE:pack.PAGE + size]
    require(_sha(kernel) == stock618.KERNEL_GZIP_SHA256, "stock kernel changed")
    dtb = mtk.boot_tree(boot)
    ids = re.findall(rb"androidboot[.]chipid=0x([0-9a-f]{32})\x00", dtb)
    require(len(ids) == 1 and _sha(ids[0]) == manifest["hardware"]["identity_sha256"],
            "boot hardware binding mismatch")
    expected = stockboot.device_tree(source, ids[0], "a", root_lebs=report.root_lebs,
                                     data_lebs=report.data_lebs,
                                     diagnostic=manifest.get("diagnostic_boot", False))
    require(dtb == expected, "boot changed non-binding device-tree properties")
    header, payload = pack.unsigned(kernel, dtb, kernel_addr=kernel_addr)
    require(boot[:pack.PAGE] == header and boot[pack.PAGE:pack.PAGE + len(payload)] == payload,
            "invalid stock boot envelope")
    mtk.check_pair(boot[pack.PAGE + len(payload):], payload, header)

    extras = stocktrial.files()
    marker = "etc/rg500l-stock/slot"
    rc = "etc/rc.d/S0000rg-stock-trial"
    ready_rc = stocktrial.READY_RC
    guards = {
        "lib/preinit/80_mount_root": HERE / "stock/preinit-mount-root",
        "sbin/sysupgrade": HERE / "stock/sysupgrade",
        "sbin/upgraded": HERE / "stock/upgraded",
    }
    removed = ("etc/rc.d/S99zmtk_boot_done", "etc/init.d/zmtk_boot_done",
               "etc/rc.d/S001restore", "etc/init.d/1restore")
    with upgrade.memory(squash) as fd:
        entries = inputs._entries(fd, (marker, rc, ready_rc, *extras, *guards, *removed))
        require(not set(removed).intersection(entries), "automatic clone or restore remains")
        require(inputs._read(fd, marker, 8) == b"a\n", "root belongs to another slot")
        inputs._link(entries, rc, "../init.d/rg-stock-trial")
        inputs._link(entries, ready_rc, "../init.d/rg-stock-trial")
        for name, (content, mode) in extras.items():
            require(mode == 0o755 and entries.get(name, ("",))[0] == "-rwxr-xr-x",
                    "wrong trial executable mode: " + name)
            require(inputs._read(fd, name, 1 << 20) == content, "wrong trial helper: " + name)
        for name, path in guards.items():
            require(inputs._read(fd, name, 1 << 20) == path.read_bytes(),
                    "wrong trial root guard: " + name)

    evidence = _json(directory / "media-qemu.json")
    log = upgrade.read(directory / "media-qemu.log", 2 << 20)
    require(evidence.get("media_sha256") == manifest["files"]["root.ubi"]["sha256"]
            and evidence.get("log_sha256") == _sha(log)
            and evidence.get("kernel_sha256") ==
            _digest_file(LINUX / "arch/arm64/boot/Image")
            and evidence.get("beb_limits") == [2, 20]
            and b"STOCK-MEDIA STOP" not in log
            and all(line in log for line in
                    (b"STOCK-MEDIA BEB=2 PASS", b"STOCK-MEDIA BEB=20 PASS", b"STOCK-MEDIA PASS")),
            "missing or mismatched isolated media mount evidence")
    return manifest


def verify(directory):
    """Authenticate files, slot bindings, root guards and the isolated mount receipt."""
    return _verify(directory, stock618.inspect())


def build(output, *, capture=CAPTURE):
    """Publish only a fully checked offline A-trial directory; no device operations."""
    output = Path(output).absolute()
    require(output.parent.is_dir() and not os.path.lexists(output),
            "output must be a new directory")
    require(output.parent.resolve().is_relative_to(WORK.resolve()),
            "stock trial outputs must stay under project work/")
    capture = mtdpolicy.private_dir(Path(capture).absolute())
    info = upgrade.read(capture / "devinfo", 800)
    raw1 = upgrade.read(capture / "raw1", 2 << 20)
    marker = upgrade.read(capture / "release", 128)
    fields = marker.splitlines()
    require(len(fields) == 3 and fields[0] == b"15" and fields[2] == b"b"
            and re.fullmatch(rb"[0-9a-f]{32}", fields[1]) is not None,
            "capture is not serial 15 B")
    source = stock618.inspect()
    identity = stockboot.verify_identity(source, info, raw1)
    signer = mtk.TestSigner(TOP / "private/keys")
    extras = stocktrial.files()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockrelease-") as name:
        stage = Path(name)
        root_path = stage / "root.sqfs"
        stockroot.build(root_path, release=source, slot="a",
                        extras=[stockroot.Extra(Path(p), data, mode)
                                for p, (data, mode) in extras.items()])
        raw = upgrade.read(root_path, ubi.ROOT_LIMIT)
        used = struct.unpack_from("<Q", raw, 40)[0]
        require(96 <= used <= len(raw) and len(raw) == mtk.align(used, ubi.PAGE)
                and not any(raw[used:]), "invalid built SquashFS padding")
        squash = memoryview(raw)[:mtk.align(used)]
        template = upgrade.read(PRIVATE / "original/mtd28", 1 << 20)[:3680]
        signature = signer.sign_pair(template, squash, b"")
        slot_root = stockmedia.Root("a", squash, signature)
        plan = stockmedia.geometry(squash, slot="a")
        boot = stockboot.build(source, info, raw1, slot="a", root_lebs=plan.root_lebs,
                               data_lebs=plan.data_lebs, signer=signer)
        _put(stage / "boot.img", boot)
        _put(stage / "root_ro.sig", signature)
        media = stockmedia.build(slot_root)
        end = len(media)
        view = memoryview(media)
        while view[end - ubi.PEB:end] == stockmedia.ERASED_PEB:
            end -= ubi.PEB
        _put(stage / "root.ubi", media)
        media_sha = _sha(media)
        del view, media
        log = stockmedia_sim.run(stage / "root.ubi", slot_root).encode()
        _put(stage / "media-qemu.log", log)
        _put(stage / "media-qemu.json", json.dumps({
            "media_sha256": media_sha, "log_sha256": _sha(log),
            "kernel_sha256": _digest_file(LINUX / "arch/arm64/boot/Image"),
            "beb_limits": [2, 20],
        }, indent=2).encode() + b"\n")
        manifest = {
            "format": FORMAT, "slot": "a", "kernel": "6.18.55",
            "ota_sha256": stock618.OTA_SHA256,
            "source": {"serial": 15, "slot": "b", "batch": fields[1].decode(),
                       "release_sha256": _sha(marker)},
            "hardware": {"devinfo_sha256": _sha(info),
                         "raw1_signature_sha256": _sha(raw1[4096:4224] + raw1[4256:4384]),
                         "identity_sha256": _sha(identity)},
            "geometry": {"root_lebs": plan.root_lebs, "data_lebs": plan.data_lebs,
                         "bad_blocks": 0},
            "files": {},
        }
        for filename, (mtd, _) in FILES.items():
            path = stage / filename
            size = path.stat().st_size
            manifest["files"][filename] = {
                "mtd": mtd, "bytes": size, "sha256": _digest_file(path),
                "write_bytes": end if filename == "root.ubi" else size,
            }
        _put(stage / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True).encode() + b"\n")
        _verify(stage, source)
        root_path.unlink()
        stage.rename(output)
    return manifest


def build_boot_update(previous, output, *, capture=CAPTURE, diagnostic=False):
    """Relocate only the boot of the recorded first trial; retain its root bytes."""
    previous = mtdpolicy.private_dir(Path(previous).absolute())
    output = Path(output).absolute()
    require(output.parent.is_dir() and not os.path.lexists(output)
            and output.parent.resolve().is_relative_to(WORK.resolve()),
            "boot update needs a new directory inside project work/")
    source = stock618.inspect()
    # The first trial used the unmodified vendor load address. Authenticate
    # that exact historical envelope before retaining its root and evidence.
    old = _verify(previous, source, kernel_addr=stock618.KERNEL_ADDR)
    receipt = _json(previous / "receipt.json")
    # Installation receipts hash the canonical JSON, not its pretty printing.
    old_manifest_sha = _sha((json.dumps(old, sort_keys=True,
                                        separators=(",", ":")) + "\n").encode())
    require(receipt.get("format") == "rg500l-stock-install-receipt-v1"
            and receipt.get("status") == "control-updated"
            and receipt.get("writes") == [29, 28, 27]
            and receipt.get("control") == "0f0500000e000100"
            and receipt.get("binding_sha256") == _digest_file(previous / "binding.json")
            and receipt.get("artifacts", {}).get("manifest_sha256") == old_manifest_sha
            and receipt["artifacts"].get("files") == old["files"],
            "no complete original A installation receipt")
    capture = mtdpolicy.private_dir(Path(capture).absolute())
    info = upgrade.read(capture / "devinfo", 800)
    raw1 = upgrade.read(capture / "raw1", 2 << 20)
    require(_sha(info) == old["hardware"]["devinfo_sha256"]
            and _sha(raw1[4096:4224] + raw1[4256:4384]) ==
            old["hardware"]["raw1_signature_sha256"], "different device capture")
    boot = stockboot.build(source, info, raw1, slot="a",
                           root_lebs=old["geometry"]["root_lebs"],
                           data_lebs=old["geometry"]["data_lebs"], diagnostic=diagnostic)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockboot-update-") as name:
        stage = Path(name)
        for filename in ("root.ubi", "root_ro.sig", "media-qemu.json", "media-qemu.log"):
            shutil.copyfile(previous / filename, stage / filename)
            (stage / filename).chmod(0o600)
        _put(stage / "boot.img", boot)
        manifest = json.loads(json.dumps(old))
        manifest["diagnostic_boot"] = diagnostic
        manifest["files"]["boot.img"] = {
            "mtd": 27, "bytes": len(boot), "write_bytes": len(boot), "sha256": _sha(boot),
        }
        manifest["boot_update"] = {
            "previous_manifest_sha256": old_manifest_sha,
            "previous_receipt_sha256": _digest_file(previous / "receipt.json"),
            "old_kernel_addr": stock618.KERNEL_ADDR,
            "kernel_addr": stockboot.KERNEL_ADDR,
        }
        _put(stage / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True).encode() + b"\n")
        _verify(stage, source)
        stage.rename(output)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build")
    command.add_argument("output", type=Path)
    command.add_argument("--capture", type=Path, default=CAPTURE)
    command = commands.add_parser("build-boot-update")
    command.add_argument("previous", type=Path)
    command.add_argument("--diagnostic", action="store_true")
    command.add_argument("output", type=Path)
    command.add_argument("--capture", type=Path, default=CAPTURE)
    command = commands.add_parser("verify")
    command.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "build":
        result = build(args.output, capture=args.capture)
    elif args.command == "build-boot-update":
        result = build_boot_update(args.previous, args.output, capture=args.capture,
                                    diagnostic=args.diagnostic)
    else:
        result = verify(args.directory)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
