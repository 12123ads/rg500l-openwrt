"""Offline RG500L AA factory admission, matched boot recovery and field comparison."""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from kernel import trial
from kernel.mtk import require
from firmware import HERE, PRIVATE, fullimage, persistcheck, ubi, upgrade
from . import model, spflash

AB256_SUMS = "e92d66a1a09fdd0c7046637fb326f42689da0a11f2bb98b6a85eca94845f0829"
BACKUP_280_PMT = "030b4aa0daaf1a987fdb006536b6a4e48cc03bf879d5b6ff80badf34b64ed8f1"


def _factory_payloads(factory):
    # Authenticate the list before using its filenames. Both slots share these images.
    sums = upgrade.read(factory / "SHA256SUMS", 4096)
    require(fullimage.sha(sums) == AB256_SUMS, "unexpected AB256 SHA256SUMS")
    for line in sums.decode("ascii").splitlines():
        digest, name = line.split("  ")
        if "/" in name or not name.endswith((".img", ".bin", ".sig", ".squashfs")):
            continue
        with upgrade.regular(factory / name, 32 * 1024 * 1024) as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "unexpected AB256 payload: " + name)


def factory_inputs(factory, pmt):
    layout = fullimage.load_layout()
    scatter = spflash._scatter(upgrade.directory(factory), layout)
    require(fullimage.sha(scatter) == spflash.BOOT_ONLY_SHA, "unexpected boot-only layout")
    for name, digest in spflash.AGENTS.items():
        spflash._pinned(factory / "download_agent" / name, digest)
    raw = upgrade.read(pmt, 2 * ubi.PEB)
    digest = fullimage.sha(raw)
    require(digest != BACKUP_280_PMT, "backup PMT has 280 MiB root slots, expected AB256")
    require(len(raw) == 2 * ubi.PEB and digest == trial.PMT, "unsupported factory PMT capture")
    return layout


def _snapshots(paths, layout, signature, squash):
    """Compare existing OOB-free files. Never open device nodes or attach UBI."""
    sig_path, root_path = (path.absolute() for path in paths)
    sig_size = layout.parts[layout.sig_index][2]
    root_size = layout.parts[layout.ubi_index][2]
    with upgrade.regular(sig_path, sig_size) as sig, upgrade.regular(root_path, root_size) as raw:
        inputs = (sig, raw)
        before = [os.fstat(f.fileno()) for f in inputs]
        require([s.st_size for s in before] == [sig_size, root_size], "incomplete partition snapshot")
        require(sig.read(len(signature)) == signature, "rootfs_sig_a does not match package")
        remaining = sig_size - len(signature)
        require(sig.read(remaining).count(b"\xff") == remaining, "rootfs_sig_a tail is not erased")
        blocks, _ = layout.capacity(len(squash))
        volume = squash.ljust(blocks * ubi.LEB, b"\xff")
        persistcheck.verify_stream(raw, volume, aonly=True)
        for f, initial in zip(inputs, before):
            final = os.fstat(f.fileno())
            require(f.tell() == final.st_size == initial.st_size and
                    final.st_ctime_ns == initial.st_ctime_ns, "partition snapshot changed")


def release(args):
    policy = None
    if args.version is not None:
        policy, _ = model.policy(args, args.public)
    digest = fullimage.verify(args.package, args.public, model=policy)
    data = upgrade.read(args.package, fullimage.LIMIT)
    require(fullimage.sha(data) == digest, "package changed during verification")
    archive, metadata = fullimage.split(fullimage.split(data, 0)[0], 1)
    layout = fullimage.load_layout()
    boot, signature, squash = fullimage.members(archive, layout)
    if args.action == "recovery" and args.snapshots:
        _snapshots(args.snapshots, layout, signature, squash)
    return digest, json.loads(metadata)["rg500l"], boot


def check_sample(sample):
    require(isinstance(sample, dict) and sample.get("board") == upgrade.BOARD
            and sample.get("action") == "aonly" and sample.get("layout") == fullimage.load_layout().digest,
            "unrecognized board, boot or layout")
    for key in ("kernel", "root", "host", "network", "firewall", "dhcp", "system"):
        require(re.fullmatch("[0-9a-f]{64}", str(sample.get(key, ""))) and
                isinstance(sample[key], str), "invalid sample digest: " + key)
    macs = sample.get("macs")
    require(isinstance(macs, list) and len(macs) == 4 and all(
        isinstance(addr, str) and re.fullmatch("[0-9a-f]{64}", addr) for addr in macs)
        and len(set(macs)) == 4, "missing or repeated interface identities")
    require(isinstance(sample.get("boot"), str)
            and re.fullmatch("[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", sample["boot"]),
            "invalid boot ID")


def match(sample, meta):
    check_sample(sample)
    for key in ("kernel", "root", "layout"):
        require(sample[key] == meta[key + "_sha256"], "package mismatch: " + key)


def compare(before, after, meta):
    check_sample(before)
    match(after, meta)
    require(before["boot"] != after["boot"], "expected a different boot")
    for name in ("host", "macs", "network", "firewall", "dhcp", "system"):
        require(before[name] == after[name], "changed after upgrade: " + name)
    require(after.get("modem") == "ready" and after.get("state") == "online"
            and after.get("rat") in ("11", "13")
            and re.fullmatch(r"ccmni(?:[0-9]|1[0-9]|20)", str(after.get("device", ""))),
            "missing online 5G evidence")


def pair(samples, meta):
    require(meta.get("format") == 2 and meta.get("profile") == "cellular"
            and meta.get("boot") == "fixed-a", "requires generic cellular release")
    a, b, c, d = samples
    compare(a, b, meta)
    compare(c, d, meta)
    require(b["host"] != d["host"] and set(b["macs"]).isdisjoint(d["macs"])
            and len({s["boot"] for s in samples}) == 4, "same device or overlapping identities")


def sample(path):
    def unique(fields):
        result = dict(fields)
        require(len(result) == len(fields), "duplicate capture field")
        return result

    return json.loads(upgrade.read(path, 4096), object_pairs_hook=unique)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    factory = sub.add_parser("factory", help="check inputs only, never approve a flash")
    recovery = sub.add_parser("recovery", help="prepare matched boot only, never touch a device")
    compare = sub.add_parser("compare", help="compare before/after captures to one signed package")
    for cmd in (factory, recovery):
        cmd.add_argument("--factory", type=Path, required=True)
        cmd.add_argument("--pmt", type=Path, required=True)
    for cmd in (compare, recovery):
        cmd.add_argument("--package", type=Path, required=True)
        cmd.add_argument("--public", type=Path, default=HERE / "model.pub")
        cmd.add_argument("--version", required=cmd is compare, type=int)
        cmd.add_argument("--hash-file", type=Path, default=PRIVATE / "model-root.hash")
        cmd.add_argument("--runtime", type=Path, required=cmd is compare)
        cmd.set_defaults(profile="cellular", previous=None)
    recovery.add_argument("--capture", required=True, type=Path)
    recovery.add_argument("--profile", choices=("cellular", "management"), default="cellular")
    recovery.add_argument("--snapshots", type=Path, nargs=2, metavar=("MTD28", "MTD29"),
                          help="compare detached root signature and UBI snapshots before kit checks")
    kit = recovery.add_mutually_exclusive_group(required=True)
    kit.add_argument("--output", type=Path, help="create a new private boot-only kit")
    kit.add_argument("--verify-kit", type=Path, help="recheck an existing kit without modifying it")
    compare.add_argument("samples", type=Path, nargs=4, metavar="CAPTURE")
    args = parser.parse_args(argv)
    try:
        if args.action != "compare":
            if args.action == "recovery" and args.profile == "management":
                require(args.version is not None, "management recovery requires a model version")
            layout = factory_inputs(args.factory.absolute(), args.pmt.absolute())
            if args.action == "factory":
                _factory_payloads(args.factory.absolute())
                print("PASS: AB256 payload hashes, scatter, PMT and agents match.")
                print("SDK test keys. Device trust unverified. No direct stock installation.")
                return 0
        args.package = args.package.absolute()
        args.public = args.public.absolute()
        args.hash_file = args.hash_file.absolute()
        if args.runtime:
            args.runtime = args.runtime.absolute()
        digest, meta, boot = release(args)
        if args.action == "compare":
            pair([sample(p.absolute()) for p in args.samples], meta)
            print("PASS: two distinct field records match kernel, root, identity and 5G state", digest)
            print("Separate evidence required for login, isolation and actual traffic.")
        else:
            match(sample(args.capture.absolute()), meta)
            if args.verify_kit is not None:
                spflash.verify(args.verify_kit.absolute(), boot, layout)
                print("PASS: existing boot-only kit matches the signed package and recorded root", digest)
            else:
                spflash.create(args.output.absolute(), boot, args.factory.absolute(), layout)
                print("PASS: offline boot-only kit for the recorded root", digest)
            if args.snapshots:
                print("PASS: detached rootfs_sig_a and logical root match the signed package.")
                print("Snapshot freshness, NAND health and UBIFS contents remain unverified.")
            else:
                print("No partition snapshots checked. Verify the installed root and signature separately.")
            print("Do not use after an interrupted root update.")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
