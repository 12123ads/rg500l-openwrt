"""Offline verification and clean B-to-A bootstrap media."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from kernel import pack
from kernel.mtk import require
from . import (WORK, abbuild, abrelease as ar, abupdate, dual, fullimage, image,
               mtdpolicy, ubi, ubiprobe, upgrade)
from .full import early, inputs, install


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _first(release):
    data, pair = release
    require(data["serial"] == 8 and len(pair) == 2, "expected initial release")
    for slot, candidate in zip("ab", pair, strict=True):
        ar.marker(data["serial"], data["batch"], slot)
        require(candidate.bundle.slot == slot and
                fullimage.sha(candidate.volume) == data["slots"][slot]["root_sha256"],
                "wrong bootstrap root")
    return _json(data)


def verify_bootstrap(run, release, public, pin, backup, refs):
    """Return verified bytes so the caller need not reopen any special image."""
    root = mtdpolicy.private_dir(Path(run)) / "bootstrap"
    raw = _first(release)
    require(fullimage.sha(raw) == pin, "wrong bootstrap release pin")
    data, pair = release
    pins = ar.pins_from_backup(backup)
    require(raw == ar.record(8, data["batch"], pair, pins), "wrong bootstrap pair")
    limits = {"bridge.img": pack.BOOT_SIZE, "rollback.img": pack.BOOT_SIZE, "abbridge": 4 << 20}
    names = {*limits, "manifest.json", "manifest.sig"}
    ar._members(root, names)
    msg = ar._read(root / "manifest.json", 4096)
    upgrade.check_signature(msg, ar._read(root / "manifest.sig", 256), public)
    record = json.loads(msg.decode("ascii"), object_pairs_hook=ar._unique)
    fields = ("bridge_kernel", "rollback_kernel", "rollback_preinit")
    require(isinstance(record, dict) and all(isinstance(record.get(k), str) and
            re.fullmatch("[a-f0-9]{64}", record[k]) for k in fields), "bad bootstrap digests")
    extras = {name: ar._read(root / name, limit) for name, limit in limits.items()}
    ar._members(root, names)
    expected = dict(board=upgrade.BOARD, format="rg500l-ab256-bootstrap-v1", release=pin,
                    files={k: fullimage.sha(v) for k, v in extras.items()},
                    **{k: record[k] for k in fields})
    require(msg == _json(expected), "wrong bootstrap manifest or files")
    a = pair[0]
    boot, rollback = extras["bridge.img"], extras["rollback.img"]
    sources = ("abbridge.c", "abmanifest.c")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        src = Path(tmp)
        abbuild.headers(src, pins, refs, backup, pin)
        init = abbuild.program(src, "abinit", sources, flags=("-DAB_BRIDGE_INIT",))
        rd = abbuild.bridge_rd(src, init)
        key = record["bridge_kernel"]
        kernel = image.validated(boot, early.bridge_tree(key))
        require(fullimage.sha(kernel) == key, "wrong bridge kernel")
        ubiprobe.check_bridge_kernel(kernel, rd)

        folder = src / "rollback"
        folder.mkdir(mode=0o700)
        rd = dual.release_initramfs(folder, ubi.payload(a.volume), a.volume, "a", rollback=True)
        require(fullimage.sha(upgrade.read(folder / "preinit", 32768)) == record["rollback_preinit"],
                "wrong rollback preinit")
        key = record["rollback_kernel"]
        tree = early.release_tree(key, a.volume, "a", serial=8, batch=data["batch"],
                                  preinit=record["rollback_preinit"], rollback=True)
        image.nand_tree(tree)
        kernel = image.validated(rollback, tree)
        require(fullimage.sha(kernel) == key, "wrong rollback kernel")
        image.check_adb(kernel, tree)
        ubiprobe.check_release_kernel(kernel, rd, "a", rollback=True)

        require(abbuild.bridge_program(src, a, boot, rollback) == extras["abbridge"],
                "wrong bootstrap helper")
    return extras


def _cache_tree(source, cache, raw, release):
    data, pair = release
    ar._tree_names(source, data)
    require(ar._read(source / "manifest.json", ar.LIMIT) == raw, "changed release manifest")
    cache.mkdir(mode=0o700)
    install.put(cache / "manifest.json", raw, 0o600)
    install.put(cache / "manifest.sig", ar._read(source / "manifest.sig", 256), 0o600)
    if data["format"] == ar.FORMAT_V2:
        row = data["vendor_info"]
        vendor = ar._read(source / "vendor_info", ar.VENDOR_LIMIT)
        require(ar.vendor_metadata(vendor) == row, "changed vendor_info")
        install.put(cache / "vendor_info", vendor, 0o600)
    for candidate in pair:
        slot = candidate.bundle.slot
        (cache / slot).mkdir(mode=0o700)
        for name, blob in zip(abupdate.NAMES, candidate.bundle.parts(), strict=True):
            require(ar._read(source / slot / name, len(blob)) == blob, "changed release payload")
            install.put(cache / slot / name, blob, 0o600)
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
                key = inputs._read(fd, "etc/rg500l/maintenance.pub", 4096)
            public = temp / "key"
            install.put(public, key, 0o600)
            with ar._release_tree(source, public, fullimage.sha(raw)) as (tree, _):
                _cache_tree(tree, staged, raw, release)
        staged.rename(cache)


def reset_seed(seed, transaction):
    seed.mkdir(mode=0o700)
    for name in ("upper", "work"):
        path = seed / name
        path.mkdir(mode=0o755)
        path.chmod(0o755)
    state = seed / "rg-ab"
    state.mkdir(mode=0o700)
    install.put(state / "transaction.json", _json(transaction), 0o600)
    # fstools discards an unknown or pending overlay before pivot.
    (seed / ".fs_state").symlink_to("2")
    return state


def make(run, release, slot, purpose, boot_id, output):
    """Keep the private input tree beside the new image as OUTPUT.seed."""
    run = mtdpolicy.private_dir(Path(run).absolute())
    output = Path(output).absolute()
    require(slot == "a" and purpose in ("bootstrap", "rollback-test"), "invalid reset target")
    require(isinstance(boot_id, str) and re.fullmatch(
        "[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot_id), "invalid source boot ID")
    mtdpolicy.private_dir(output.parent)
    require(output.is_relative_to(run) and not os.path.lexists(output) and
            output.relative_to(run).parts[0] not in ("release", "bootstrap"),
            "unsafe bootstrap output")
    raw = _first(release)
    data, _ = release
    tx = dict(batch=data["batch"], serial=data["serial"], source="b", target="a",
              purpose=purpose, phase="pending", control="0f0500000e000100",
              config_sha256=fullimage.sha(b"reset\n"), manifest_sha256=fullimage.sha(raw),
              boot_id=boot_id)
    seed = output.with_name(output.name + ".seed")
    state = reset_seed(seed, tx)
    _cache(run / "release", state / "current", raw, release)
    return ar.materialize(release, slot, seed, output)
