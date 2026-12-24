"""Stage authenticated repair caches for the virtual NAND."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from kernel.mtk import require
from . import abmedia, abrelease as ar, fullimage, root, ubi, upgrade


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _cache_tree(source, cache, raw, release):
    data, pair = release
    ar._tree_names(source, data)
    require(ar._read(source / "manifest.json", ar.LIMIT) == raw, "changed release manifest")
    cache.mkdir(mode=0o700)
    upgrade.put(cache / "manifest.json", raw, 0o600)
    upgrade.put(cache / "manifest.sig", ar._read(source / "manifest.sig", 256), 0o600)
    row = data["vendor_info"]
    vendor = ar._read(source / "vendor_info", ar.VENDOR_LIMIT)
    require(ar.vendor_metadata(vendor) == row, "changed vendor_info")
    upgrade.put(cache / "vendor_info", vendor, 0o600)
    for candidate in pair:
        slot = candidate.bundle.slot
        (cache / slot).mkdir(mode=0o700)
        for name, blob in zip(abmedia.NAMES, candidate.bundle.parts(), strict=True):
            require(ar._read(source / slot / name, len(blob)) == blob, "changed release payload")
            upgrade.put(cache / slot / name, blob, 0o600)
    if payloads := ar._extra(data):
        (cache / "payload").mkdir(mode=0o700)
        for row in payloads.values():
            leaf = Path("payload") / row["name"]
            with ar._private_file(source / leaf, row["length"]) as src, (cache / leaf).open("xb") as dst:
                os.fchmod(dst.fileno(), 0o600)
                require(os.fstat(src.fileno()).st_size == row["length"], "changed shared payload size")
                digest = hashlib.sha256()
                ar._transfer(src, dst, row["length"], digest)
                require(digest.hexdigest() == row["sha256"], "changed shared release payload")
    ar._tree_names(source, data)


def _cache(source, cache, raw, release):
    require(not os.path.lexists(cache), "repair cache already exists")
    with tempfile.TemporaryDirectory(dir=cache.parent) as name:
        temp = Path(name)
        staged = temp / "current"
        if source.is_dir():
            _cache_tree(source, staged, raw, release)
        else:
            # The preverified root supplies the same key used by materialize().
            with upgrade.memory(ubi.payload(release[1][0].volume)) as fd:
                key = root.read_file(fd, "etc/rg500l/maintenance.pub", 4096)
            public = temp / "key"
            upgrade.put(public, key, 0o600)
            with ar._release_tree(source, public, fullimage.sha(raw)) as (tree, _):
                _cache_tree(tree, staged, raw, release)
        staged.rename(cache)
