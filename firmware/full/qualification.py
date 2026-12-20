"""Read-only checks for the RG500L AA AB256 repartitioning test package and model 6 A snapshots."""
import argparse
import hashlib
import os
import sys
from pathlib import Path

from kernel import trial
from kernel.mtk import require
from firmware import fullimage, persistcheck, ubi, upgrade
from . import spflash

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
    spflash.verify_factory(upgrade.directory(factory), layout)
    raw = upgrade.read(pmt, 2 * ubi.PEB)
    digest = fullimage.sha(raw)
    require(digest != BACKUP_280_PMT, "backup PMT has 280 MiB root slots, expected AB256")
    require(len(raw) == 2 * ubi.PEB and digest == trial.PMT, "expected the verified AB256 PMT capture")
    _factory_payloads(factory)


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
        persistcheck.verify_stream(raw, volume, expanded=True)
        for f, initial in zip(inputs, before):
            final = os.fstat(f.fileno())
            require(f.tell() == final.st_size == initial.st_size and
                    final.st_ctime_ns == initial.st_ctime_ns, "partition snapshot changed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    factory = sub.add_parser("factory", help="check the AB256 repartitioning test package without flashing")
    factory.add_argument("--factory", type=Path, required=True,
                           help="RG500L-EU_OpenWrt_23.05.3_AB256 directory (not the F package or the 280 MiB backup)")
    factory.add_argument("--pmt", type=Path, required=True)
    snapshots = sub.add_parser("snapshots", help="check offline MTD28 and MTD29 against cellular 6")
    snapshots.add_argument("package", type=Path)
    snapshots.add_argument("signature", type=Path, help="full rootfs_sig_a snapshot")
    snapshots.add_argument("root", type=Path, help="full rootfs_a snapshot without OOB")
    args = parser.parse_args(argv)
    try:
        if args.action == "snapshots":
            _, sig, squash, _ = fullimage.verify(args.package.absolute())
            _snapshots((args.signature, args.root), fullimage.load_layout(), sig, squash)
            print("PASS: detached signature and logical root match the signed release.")
            print("No UBIFS, hardware health or snapshot freshness checks.")
        else:
            factory_inputs(args.factory.absolute(), args.pmt.absolute())
            print("PASS: AB256 payload hashes, scatter, PMT and agents match.")
            print("SDK test keys. Device trust unverified. No direct stock installation.")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
