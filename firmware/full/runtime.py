"""Local authorized RG500L-EU modem imports. Redistribution requires separate permission."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import posixpath
import stat
import tempfile

from firmware import vendor
from kernel.mtk import require

COMPATIBILITY = "rg500l-eu-mt6890-musl-v1"
# Canonical vendor.closure output pins roles, ELF dependencies, links, APNs and file hashes.
MANIFEST_SHA256 = "d206285055f712f697164d31e87e148925434e4985a7949a05c204340734ebc3"
MOUNTS = {"dev", "proc", "sys", "tmp", "mnt/vendor", "etc/quectel", "customer", "data"}
ALIASES = {"usr/lib64": "lib", "var": "tmp"}


def _path(path):
    path = path.absolute()
    require(path.resolve() == path and ".." not in path.parts, "unsafe runtime path")
    return path


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate runtime metadata")
    return result


def _manifest(source, *, image_members=None):
    meta = source / "vendor.json"
    info = meta.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= 131072, "invalid runtime metadata")
    entries = json.loads(meta.read_bytes(), object_pairs_hook=_unique)
    # A newer local runtime can supply metadata for an older signed image.
    # The image's selected entries must still match the complete v1 pin.
    if image_members is not None:
        entries = {name: meta for name, meta in entries.items() if name in image_members}
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    require(hashlib.sha256(encoded).hexdigest() == MANIFEST_SHA256,
            "incompatible modem runtime, expected " + COMPATIBILITY)
    return entries


def _check(root, entries, output=None):
    required = MOUNTS | {"usr/lib"}
    dirs = required | {str(parent) for name in set(entries) | required
                       for parent in Path(name).parents if parent != Path(".")}
    require(stat.S_ISDIR(root.lstat().st_mode), "invalid vendor root")
    for name in sorted(dirs):
        require(stat.S_ISDIR((root / name).lstat().st_mode), "invalid vendor directory")
    actual = {str(p.relative_to(root)) for p in root.rglob("*")}
    require(actual == dirs | entries.keys() | ALIASES.keys(), "unexpected vendor contents")
    if output:
        output.mkdir()
        output.chmod(0o755)
        for name in sorted(dirs):
            (output / name).mkdir()
            (output / name).chmod(0o755)
    links = ALIASES.copy()
    for name, item in entries.items():
        if "link" in item:
            links[name] = posixpath.relpath(item["link"], posixpath.dirname(name))
            continue
        path = root / name
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_size == item["bytes"], "invalid vendor file " + name)
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == item["sha256"], "vendor digest " + name)
        mode = 0o755 if data.startswith(b"\x7fELF") else 0o644
        require(stat.S_IMODE(info.st_mode) == mode, "vendor permissions " + name)
        if output:
            (output / name).write_bytes(data)
            (output / name).chmod(mode)
    for name, target in links.items():
        path = root / name
        require(path.is_symlink() and os.readlink(path) == target, "vendor link " + name)
        if output:
            (output / name).symlink_to(target)


def verify(source: Path):
    source = _path(source)
    _check(source / "vendor", _manifest(source))
    return COMPATIBILITY


def install(source: Path, dest: Path):
    source, dest = _path(source), _path(dest)
    root = source / "vendor"
    require(not dest.is_relative_to(root) and not source.is_relative_to(dest)
            and dest.name == "vendor", "invalid runtime destination")
    entries = _manifest(source)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        new = Path(tmp) / "vendor"
        _check(root, entries, new)
        old = Path(tmp) / "old"
        if dest.exists():
            require(dest.is_dir(), "invalid vendor destination")
            dest.rename(old)
        try:
            new.rename(dest)
        except OSError:
            if old.exists():
                old.rename(dest)
            raise
    return COMPATIBILITY


def import_runtime(source: Path, destination: Path):
    """Publish a new private input directory, never replace an existing private tree."""
    source, destination = _path(source), _path(destination)
    require(not destination.exists() and not destination.is_relative_to(source),
            "choose a new runtime directory outside the source")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        bundle = Path(tmp) / "bundle"
        bundle.mkdir(mode=0o700)
        out = bundle / "vendor"
        if source.is_dir():
            entries = _manifest(source)
            _check(source / "vendor", entries, out)
        else:
            require(source.is_file(), "expected factory SquashFS")
            with source.open("rb") as image:
                require(image.read(4) == b"hsqs", "expected factory SquashFS")
            entries = vendor.extract(source, Path(tmp) / "system", out)
        (bundle / "vendor.json").write_text(json.dumps(entries, indent=2) + "\n")
        verify(bundle)
        bundle.rename(destination)
    return COMPATIBILITY


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="authorized runtime directory or factory SquashFS")
    parser.add_argument("--import-to", type=Path, help="new private directory (default: verify only)")
    args = parser.parse_args()
    print(import_runtime(args.source, args.import_to) if args.import_to else verify(args.source))
