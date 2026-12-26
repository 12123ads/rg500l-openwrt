"""Build and independently verify signed AB256 v2 releases."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from kernel.mtk import require
from . import HERE, WORK, abmedia, fullimage, identity, mtdpolicy, root, ubi, upgrade
from .abrecord import (
    FORMAT_V2, OTA_SERIAL, OTA_LIMIT, VENDOR_LIMIT, ENDC, OTA_NAMES, MODEL, ORDER, SYSTEM,
    LIMIT, slot_pairs, pins_from_backup, sizes, marker, _payload_region, _payload_rows,
    regions, header, Candidate, vendor_metadata, record, _record, _unique, _metadata, _extra,
    _files,
)
from .abwire import (
    _private_file, _read, _members, _tree_names, _read_metadata, _transfer, _SingleGzip,
    _transport, _release_tree, _authenticate_tree, authenticate, _write_tar, pack,
)


def checked_pair(directory, public, pin, pins, inspect):
    """Bind both authenticated roots to the same recipe and to their own slot."""
    raw, data, bundles = authenticate(directory, public, pin)
    return _check_contents(raw, data, bundles, public, pins, inspect)


def _check_contents(raw, data, bundles, public, pins, inspect):
    serial, batch = data["serial"], data["batch"]
    pair = []
    accounts = []
    for bundle in bundles:
        item, shadow = inspect(bundle, public, marker(serial, batch, bundle.slot))
        require(item.bundle == bundle and shadow, "unbound slot inspection")
        pair.append(item)
        accounts.append(shadow)
    require(accounts[0] == accounts[1], "different factory accounts")
    require(raw == _record(serial, batch, pair, pins, _extra(data), data.get("vendor_info")),
            "wrong release pair, layout or contents")
    return data, pair


def _deliver(stage, destination, pin):
    receipt = destination.with_name(destination.name + ".pin")
    with ExitStack() as undo:
        fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        undo.callback(receipt.unlink)
        with os.fdopen(fd, "w") as stream:
            stream.write(pin + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        require(not os.path.lexists(destination), "release destination changed")
        if stage.is_dir():
            stage.rename(destination)
        else:
            # An OTA is a regular file. Never replace a concurrent publisher.
            os.link(stage, destination)
        undo.pop_all()


def publish(directory, public, secret, serial, batch, candidates, pins, payloads=None, *, vendor_info=None):
    parent = mtdpolicy.private_dir(directory.parent)
    receipt = directory.with_name(directory.name + ".pin")
    require(not os.path.lexists(directory) and not os.path.lexists(receipt), "release exists")
    files = payloads or {}
    raw = record(serial, batch, candidates, pins, files, vendor_info=vendor_info)
    sig = upgrade.sign(raw, secret)
    upgrade.check_signature(raw, sig, public)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        temp = Path(name)
        stage = temp / "out"
        stage.mkdir(mode=0o700)
        for item in candidates:
            sub = stage / item.bundle.slot
            sub.mkdir(mode=0o700)
            for dest, blob in zip(abmedia.NAMES, item.bundle.parts(), strict=True):
                upgrade.put(sub / dest, blob, 0o600)
        upgrade.put(stage / "vendor_info", vendor_info, 0o600)
        if files:
            (stage / "payload").mkdir(mode=0o700)
            for filename, blob in files.items():
                upgrade.put(stage / "payload" / filename, blob, 0o600)
        upgrade.put(stage / "manifest.json", raw, 0o600)
        upgrade.put(stage / "manifest.sig", sig, 0o600)
        pin = fullimage.sha(raw)
        _deliver(stage, directory, pin)
    return pin


def release_password():
    # Each build consumes its own override before any child process runs.
    identity.trial_secret.cache_clear()
    identity.trial_secret()


def _profile():
    require(not any(k.startswith("RG_TRIAL_") for k in os.environ)
            and os.environ.get("FW_PROFILE", "cellular") == "cellular",
            "release requires the plain cellular profile")


def _clone_pins(baseline, public, serial, previous):
    """Use the verified same-unit capture, or a later signed source release."""
    if previous is None:
        return baseline
    require(serial >= OTA_SERIAL, "clone sources require a v2 release")
    path, pin = previous
    with _release_tree(Path(path).absolute(), public, pin) as (tree, (_, _, data, _)):
        require(data["serial"] < serial, "clone source must be an earlier release")
        pins = {}
        for base, row in zip(ORDER, data["slots"]["a"]["regions"], strict=True):
            if row["kind"] == "clone":
                pins[base] = row["sha256"]
        erased = b"\xff" * 65536
        for relative, row in _files(data):
            with _private_file(tree / relative, row["capacity"]) as stream:
                require(os.fstat(stream.fileno()).st_size == row["length"], "wrong clone source length")
                digest = hashlib.file_digest(stream, "sha256")
                require(digest.hexdigest() == row["sha256"], "changed clone source: " + relative)
            if row["kind"] == "payload":
                # The previous NAND writer fills the unused tail with erased bytes.
                for offset in range(row["length"], row["capacity"], len(erased)):
                    digest.update(erased[:row["capacity"] - offset])
                pins[_payload_region(row["name"])] = digest.hexdigest()
        return pins


def _check_mapping(data, bundles, pins):
    extra = _extra(data)
    for bundle in bundles:
        require(data["slots"][bundle.slot]["regions"] == regions(bundle.slot, pins, bundle, extra),
                "wrong partition mapping or clone source")
    return extra


def verify(directory, public, pin, backup, *, previous=None):
    _profile()
    with _release_tree(directory, public, pin) as (tree, meta):
        raw, data, bundles = _authenticate_tree(tree, meta)
        require(data["format"] == FORMAT_V2, "expected a v2 release")
        baseline = pins_from_backup(backup)
        pins = _clone_pins(baseline, public, data["serial"], previous)
        extra = _check_mapping(data, bundles, pins)
        from . import abbuild
        def inspect(bundle, public, expected):
            return abbuild.inspect(bundle, public, expected, data["slots"][bundle.slot], pins, extra)
        release = _check_contents(raw, data, bundles, public, pins, inspect)
        require(release[1][0].med == release[1][1].med,
                "different slot transport modes")
        abbuild.cross_check(tree, public, pin, baseline, data)
        return release


def _read_payloads(serial, paths):
    if not paths:
        return {}
    require(serial >= OTA_SERIAL, "additional payloads require a v2 release")
    files = {}
    seen = set()
    pairs = slot_pairs()
    geometry = mtdpolicy.geometry()
    for source, pin in paths:
        path = Path(source).absolute()
        base = _payload_region(path.name)
        require(base not in seen and re.fullmatch("[a-f0-9]{64}", pin),
                "duplicate partition or bad source pin: " + path.name)
        with upgrade.regular(path, geometry[pairs[base][0]][2]) as stream:
            before = os.fstat(stream.fileno())
            content = stream.read(before.st_size)
            require(len(content) == before.st_size and os.path.samestat(before, path.lstat())
                    and before.st_ctime_ns == os.fstat(stream.fileno()).st_ctime_ns
                    and fullimage.sha(content) == pin, "changed or unapproved OTA payload: " + path.name)
        files[path.name] = content
        seen.add(base)
    return files


def _vendor_input(backup, source):
    if source is not None:
        path, pin = source
        raw = upgrade.read(Path(path).absolute(), VENDOR_LIMIT)
        require(fullimage.sha(raw) == pin, "wrong independent vendor_info pin")
    else:
        volume = ubi.root_volume(upgrade.read(backup / "mtd42", ubi.ROOT_LIMIT))
        require(fullimage.sha(volume) == fullimage.B_VOLUME, "foreign AB256 vendor_info root")
        with upgrade.memory(ubi.payload(volume)) as fd:
            name = "etc/vendor_info"
            root.regular_file(root.entries(fd, (name,)), name, maximum=VENDOR_LIMIT)
            raw = root.read_file(fd, name, VENDOR_LIMIT)
    vendor_metadata(raw)
    return raw


def build(backup, public, secret, directory, serial, *, payloads=(), previous=None,
          vendor_info=None):
    _profile()
    require(serial >= OTA_SERIAL, "only v2 OTA releases are built")
    if serial == 39:
        require("CONFIG_RG500L_MED_RESIDENT=y" in (HERE / "target/config-6.18").read_text().splitlines(),
                "Release 39 is MED-only; build it on the med branch")
    batch = secrets.token_hex(16)
    marker(serial, batch, "a")
    release_password()
    parent = mtdpolicy.private_dir(directory.parent)
    require(not os.path.lexists(directory) and not os.path.lexists(directory.with_name(directory.name + ".pin")),
            "release exists")
    require(secret != public and secret.parent != directory, "unsafe key path")
    _read(secret, 4096)
    upgrade.check_signature(b"AB256\n", upgrade.sign(b"AB256\n", secret), public)
    baseline = pins_from_backup(backup)
    pins = _clone_pins(baseline, public, serial, previous)
    files = _read_payloads(serial, payloads)
    vendor = _vendor_input(backup, vendor_info)
    from . import abbuild
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        pair = abbuild.assemble(tmp, public, serial, batch, baseline, backup)
        stage = tmp / "release"
        pin = publish(stage, public, secret, serial, batch, pair, pins, files, vendor_info=vendor)
        archive = tmp / "release.ota"
        pack(stage, public, pin, archive)
        verify(archive, public, pin, backup, previous=previous)
        _deliver(archive, directory, pin)
    return pin


def materialize(release, slot, seed, output):
    """Use only a preverified pair and a non-recursive local cache."""
    from . import abmedia
    data, pair = release
    require(slot in ("a", "b") and len(pair) == 2, "unknown release target")
    candidate = pair[slot == "b"]
    require(candidate.bundle.slot == slot and
            fullimage.sha(candidate.volume) == data["slots"][slot]["root_sha256"],
            "wrong target slot")
    cache = seed / "rg-ab/current"
    mtdpolicy.private_dir(seed)
    mtdpolicy.private_dir(seed / "rg-ab")
    mtdpolicy.private_dir(cache)
    require((seed / ".fs_state").is_symlink() and os.readlink(seed / ".fs_state") == "2",
            "configuration volume not initialized")
    msg = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    with upgrade.memory(ubi.payload(candidate.volume)) as fd:
        key = root.read_file(fd, "etc/rg500l/maintenance.pub", 4096)
    with tempfile.TemporaryDirectory(dir=seed.parent) as name:
        pub = Path(name) / "key"
        upgrade.put(pub, key, 0o600)
        raw, _, contents = authenticate(cache, pub, fullimage.sha(msg))
        require(raw == msg and all(c.bundle == b for c, b in zip(pair, contents, strict=True)),
                "wrong repair cache")
    return abmedia.materialize(candidate.bundle, seed, output)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("build", allow_abbrev=False)
    for key in ("backup", "public", "secret"):
        create.add_argument(key, type=Path)
    create.add_argument("output", type=Path, help="new v2 OTA file")
    create.add_argument("--serial", type=int, required=True)
    create.add_argument("--vendor-info", nargs=2, metavar=("FILE", "SHA256"),
                        help="v2 vendor_info and independent file digest (defaults to the authenticated same-unit root)")
    create.add_argument("--payload", action="append", nargs=2, metavar=("FILE", "SHA256"), default=[],
                        help="v2: named AB256 component and independently approved file digest (repeatable)")
    wrap = sub.add_parser("pack", allow_abbrev=False, help="pack a signed v2 directory as a single OTA")
    wrap.add_argument("directory", type=Path)
    wrap.add_argument("public", type=Path)
    wrap.add_argument("pin")
    wrap.add_argument("output", type=Path)
    check = sub.add_parser("verify", allow_abbrev=False)
    check.add_argument("directory", type=Path, metavar="RELEASE", help="signed directory or v2 OTA file")
    check.add_argument("public", type=Path)
    check.add_argument("pin")
    check.add_argument("--backup", type=Path, required=True)
    for command in (create, check):
        command.add_argument("--clone-from", nargs=2, metavar=("RELEASE", "MANIFEST_SHA256"),
                             help="previously installed signed source for clone pins (defaults to the same-unit capture)")
    args = parser.parse_args()
    try:
        if args.command == "build":
            pin = build(args.backup.absolute(),
                        args.public.absolute(), args.secret.absolute(), args.output.absolute(), args.serial,
                        payloads=args.payload, previous=args.clone_from, vendor_info=args.vendor_info)
            print("RELEASE_PIN=" + pin)
        elif args.command == "pack":
            print("RELEASE_PIN=" + pack(args.directory.absolute(), args.public.absolute(), args.pin,
                                        args.output.absolute()))
        else:
            require(re.fullmatch("[0-9a-f]{64}", args.pin), "bad independent pin")
            data, _ = verify(args.directory.absolute(), args.public.absolute(), args.pin,
                             args.backup.absolute(), previous=args.clone_from)
            print("PASS AB256 release", data["serial"], data["batch"], args.pin)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise SystemExit(f"STOP: {err}") from None


if __name__ == "__main__":
    main()
