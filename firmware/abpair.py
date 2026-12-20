"""Countersign two independently pinned AB256 lab outputs. No device I/O."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from kernel.mtk import require
from . import abupdate, fullimage, mtdpolicy, upgrade
from .full import install
from .sim.native import read_candidate

POLICY = {
    "a": dict(action="resident", writable=[3, 29], fallback="original-b", automatic_confirm=False),
    "b": dict(action="peer-trial", writable=[42], fallback="a", confirmable=False,
              attempt="0e0001000f060000", expired="0f0101000e060000", timeout_s=300),
}


def record(candidates, pins):
    """Never use an uploaded slot, offset, permission mask or trial policy."""
    require(len(pins) == len(candidates) == 2 and pins[0] != pins[1], "invalid receipts")
    entries = {}
    for slot, (bundle, data), pin in zip("ab", candidates, pins, strict=True):
        require(bundle.slot == slot, "wrong slot order")
        regions = json.loads(bundle.manifest())["images"]
        entries[slot] = dict(receipt=pin, kernel=data["kernel.sha256"].decode().strip(),
                             preinit=fullimage.sha(data["hook"]), regions=regions, policy=POLICY[slot])
    require(all(a != b for a, b in zip(candidates[0][0].parts(), candidates[1][0].parts(), strict=True)),
            "one image cannot fill both slots")
    message = dict(format="rg500l-offline-pair-v1", model=7, board=upgrade.BOARD, target=upgrade.TARGET,
                   layout=mtdpolicy.AB256_SHA256, slots=entries, online=False)
    return (json.dumps(message, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def sign(directory, public, secret, message):
    require(not os.path.lexists(directory), "new private directory required")
    parent = mtdpolicy.private_dir(directory.parent)
    signature = upgrade.sign(message, secret)
    upgrade.check_signature(message, signature, public)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        stage = Path(name) / "pair"
        stage.mkdir(mode=0o700)
        install.put(stage / "manifest.json", message, 0o600)
        install.put(stage / "manifest.sig", signature, 0o600)
        require(not os.path.lexists(directory), "destination changed")
        stage.rename(directory)


def verify(directory, public, expected):
    mtdpolicy.private_dir(directory)
    require({p.name for p in directory.iterdir()} == {"manifest.json", "manifest.sig"},
            "unexpected pair directory contents")
    message = upgrade.read(directory / "manifest.json", 8192)
    signature = upgrade.read(directory / "manifest.sig", 256)
    upgrade.check_signature(message, signature, public)
    require(message == expected, "wrong pair, layout, release or recovery policy")


def check(a, pin_a, b, pin_b, manifest, public, *, secret=None):
    candidates = read_candidate(a, pin_a), read_candidate(b, pin_b, peer=True)
    message = record(candidates, (pin_a, pin_b))
    if secret is not None:
        sign(manifest, public, secret, message)
    verify(manifest, public, message)
    print("PASS AB256 offline pair, original B required for resident A, B trial only",
          fullimage.sha(message))
    return candidates


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for field in ("a", "pin_a", "b", "pin_b", "manifest", "public"):
        parser.add_argument(field, type=str if field.startswith("pin_") else Path)
    parser.add_argument("--sign-with", type=Path, help="only to issue a new detached lab manifest")
    args = parser.parse_args()
    check(args.a.absolute(), args.pin_a, args.b.absolute(), args.pin_b,
          args.manifest.absolute(), args.public.absolute(),
          secret=args.sign_with.absolute() if args.sign_with else None)
