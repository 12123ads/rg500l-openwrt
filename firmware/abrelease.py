"""Build and verify signed AB256 releases. Serial 8/9 use directories and serial 10+ produce OTA files."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from fnmatch import fnmatchcase
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
import zlib

from kernel.mtk import require
from . import WORK, abbackup, abhealth, abupdate, dual, fullimage, identity, mtdpolicy, root, ubi, upgrade
from .full import install

FORMAT = "rg500l-ab256-release-v1"
FORMAT_V2 = "rg500l-ab256-release-v2"
OTA_SERIAL = 10
OTA_LIMIT = 704 << 20
VENDOR_LIMIT = 4096
ENDC = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"
# 013424 lib/upgrade/platform.sh and do_upgrade_ab, restricted to the
# thirteen non-system pairs on the verified AB256 NAND map.
OTA_NAMES = {
    "mcf1": "MCF_OTA_1.img", "mcf2": "MCF_OTA_2.img", "md1img": "modem*.img",
    "md1dsp": "dsp*.bin", "spmfw": "spmfw*.img", "pi_img": "pi_img*.img",
    "dpm": "dpm*.img", "medmcu": "medmcu*.img", "sspm": "sspm*.img",
    "mcupm": "mcupm*.img", "lk": "lk*.img", "tee": "tee*.img", "loader_ext": "loader_ext*.img",
}
MODEL = b"cellular\ngeneric\n8\n"
ORDER = ("mcf1", "mcf2", "md1img", "md1dsp", "spmfw", "pi_img", "dpm", "medmcu",
         "sspm", "mcupm", "lk", "tee", "boot", "rootfs_sig", "rootfs", "loader_ext")
SYSTEM = dict(zip(("rootfs", "rootfs_sig", "boot"), abupdate.NAMES, strict=True))
LIMIT = 16384


def slot_pairs():
    parts = mtdpolicy.geometry()
    table = {label: i for i, (label, _, _) in enumerate(parts)}
    require({name[:-2] for name in table if name.endswith(("_a", "_b"))} == set(ORDER),
            "unexpected AB partition set")
    pairs = {}
    for name, a, b in zip(ORDER, (10, 11, *range(17, 30), 43),
                          (12, 13, *range(30, 43), 44), strict=True):
        require((table.get(name+"_a"), table.get(name+"_b")) == (a, b)
                and parts[a][2] == parts[b][2], f"wrong AB mapping for {name}")
        pairs[name] = (a, b)
    return pairs


def pins_from_backup(path):
    abbackup.verify_backup(path)
    raw = upgrade.read(path / "SHA256SUMS", 2048)
    require(fullimage.sha(raw) == abbackup._MANIFEST, "changed backup manifest")
    hashes = {int(key[3:]): digest for digest, key in
              (line.split() for line in raw.decode("ascii").splitlines())}
    return {name: hashes[b] for name, (_, b) in slot_pairs().items() if name not in SYSTEM}


def sizes(a, b):
    count = max(24, (max(a, b) + ubi.LEB - 1) // ubi.LEB)
    require(min(a, b) > 0 and count <= 32, "root outside release geometry")
    return count, root.check_space(count * ubi.LEB)


def marker(serial, batch, slot):
    require(type(serial) is int and 8 <= serial <= 2147483647 and slot in ("a", "b")
            and isinstance(batch, str) and re.fullmatch("[0-9a-f]{32}", batch),
            "invalid release identity")
    return f"{serial}\n{batch}\n{slot}\n".encode("ascii")


def _payload_region(name):
    require(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,92}", name),
            "invalid OTA filename")
    require(not fnmatchcase(name, "preloader_*.bin"),
            "Preloader requires a shared mtd0+0x40000 write and an S99 block copy to mtd1+0x40000. "
            "Both partitions are read-only for the AB256 inactive-slot writer.")
    for base, pattern in OTA_NAMES.items():
        if fnmatchcase(name, pattern):
            return base
    raise ValueError(f"unknown AB256 partition payload: {name}")


def _payload_rows(serial, files):
    if serial < OTA_SERIAL:
        require(not files, "additional payloads require a v2 release")
        return None
    if not files:
        return {}
    pairs = slot_pairs()
    parts = mtdpolicy.geometry()
    extra = {}
    for name, data in files.items():
        base = _payload_region(name)
        require(base not in extra, f"duplicate payload for {base}")
        require(type(data) is bytes and 0 < len(data) <= parts[pairs[base][0]][2],
                f"invalid AB256 payload length: {name}")
        extra[base] = dict(name=name, length=len(data), sha256=fullimage.sha(data))
    return extra


def regions(slot, pins, bundle=None, extra=None):
    require(slot in ("a", "b") and pins.keys() == set(ORDER) - SYSTEM.keys(), "bad baseline")
    parts = mtdpolicy.geometry()
    actual = {}
    if bundle is not None:
        require(bundle.slot == slot and len(bundle.signature) == 3680, "wrong slot or signature length")
        actual = {v["name"]: v for v in json.loads(bundle.manifest())["images"]}
    rows = []
    for name, pair in slot_pairs().items():
        n = pair[slot == "b"]
        label, offset, size = parts[n]
        system = name in SYSTEM
        item = dict(name=SYSTEM.get(name, name), label=label, mtd=n, offset=offset, capacity=size,
                    length=0 if system else size, sha256="" if system else pins[name])
        if system and bundle is not None:
            file = actual.pop(item["name"])
            item.update(length=file["length"], sha256=file["sha256"])
            require(file == item, "slot file geometry mismatch")
        kind = "system"
        if not system:
            require(re.fullmatch("[0-9a-f]{64}", item["sha256"]), "invalid baseline digest")
            kind = "pinned" if extra is None else "clone"
            if extra is not None and name in extra:
                item.update(extra[name])
                kind = "payload"
        rows.append(dict(item, kind=kind))
    require(not actual, "extra slot files")
    return rows


def header(pins):
    lines = ["static const struct ab_region ab_expected[2][16] = {"]
    for slot in "ab":
        lines.append("{")
        for base, row in zip(ORDER, regions(slot, pins), strict=True):
            pattern = json.dumps(OTA_NAMES[base]) if base in OTA_NAMES else "NULL"
            lines.append('    {{ {mtd}, {offset}, {capacity}, {length}, "{name}", "{label}", '
                         '"{sha256}", AB_{kind}, {pattern} }},'.format(
                             **dict(row, kind=row["kind"].upper()), pattern=pattern))
        lines.append("},")
    return "\n".join([*lines, "};", ""]).encode("ascii")


@dataclass(frozen=True)
class Candidate:
    bundle: abupdate.Bundle
    kernel: str
    preinit: str
    volume: bytes

    def description(self, pins, extra=None):
        n, remainder = divmod(len(self.volume), ubi.LEB)
        require(not remainder and 24 <= n <= 32 and all(re.fullmatch("[0-9a-f]{64}", h)
                for h in (self.kernel, self.preinit)), "invalid slot evidence")
        return dict(kernel=self.kernel, preinit=self.preinit, root_sha256=fullimage.sha(self.volume),
                    root_lebs=n, data_lebs=root.check_space(len(self.volume)),
                    regions=regions(self.bundle.slot, pins, self.bundle, extra))


def vendor_metadata(raw):
    require(type(raw) is bytes and 0 < len(raw) <= VENDOR_LIMIT, "invalid vendor_info size")
    text = raw.replace(b"\r\n", b"\n")
    require(re.fullmatch(rb"[\t\n -~]+", text), "invalid vendor_info text")
    lines = [line for line in text.split(b"\n") if b"ENDC" in line]
    require(len(lines) == 1, "missing or ambiguous vendor_info ENDC")
    mode = re.fullmatch(r"(?:QL_)?ENDC=(" + ENDC + ")", lines[0].decode("ascii"))
    require(mode, "invalid vendor_info ENDC")
    return {"ENDC": mode[1], "length": len(raw), "sha256": fullimage.sha(raw)}


def record(serial, batch, candidates, pins, payloads=None, *, vendor_info=None):
    marker(serial, batch, "a")
    require((serial >= OTA_SERIAL) == (vendor_info is not None), "vendor_info required only for v2")
    vendor = vendor_metadata(vendor_info) if vendor_info is not None else None
    return _record(serial, batch, candidates, pins, _payload_rows(serial, payloads or {}), vendor)


def _record(serial, batch, candidates, pins, extra, vendor):
    slots = {}
    for slot, candidate in zip("ab", candidates, strict=True):
        marker(serial, batch, slot)
        require(candidate.bundle.slot == slot, "wrong slot order")
        slots[slot] = candidate.description(pins, extra)
    a, b = candidates
    require(len(a.volume) == len(b.volume) and a.volume != b.volume and
            all(x != y for x, y in zip(a.bundle.parts(), b.bundle.parts(), strict=True)),
            "slot-specific release required")
    data = dict(format=FORMAT if serial < OTA_SERIAL else FORMAT_V2,
                board=upgrade.BOARD, target=upgrade.TARGET,
                layout=mtdpolicy.AB256_SHA256, serial=serial, batch=batch, slots=slots)
    if vendor is not None:
        data["vendor_info"] = vendor
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(len(raw) <= LIMIT, "manifest overflow")
    return raw


@contextmanager
def _private_file(path, limit):
    with upgrade.regular(path, limit) as stream:
        before = os.fstat(stream.fileno())
        require(before.st_uid == os.getuid() and stat.S_IMODE(before.st_mode) == 0o600,
                f"wrong release file permissions: {path.name}")
        yield stream
        after = os.fstat(stream.fileno())
        require(before.st_size == after.st_size and before.st_ctime_ns == after.st_ctime_ns
                and os.path.samestat(after, path.lstat()), "changed release file")


def _read(path, limit):
    with _private_file(path, limit) as stream:
        data = stream.read(limit + 1)
        require(len(data) == os.fstat(stream.fileno()).st_size, "changed release file")
        return data


def _members(directory, names):
    mtdpolicy.private_dir(directory)
    require({p.name for p in directory.iterdir()} == set(names), "unexpected release contents")


def _unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "duplicate manifest field")
    return values


def _metadata(raw, signature, public, pin):
    require(fullimage.sha(raw) == pin, "invalid independent release pin")
    upgrade.check_signature(raw, signature, public)
    data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
    require(type(data) is dict, "bad release manifest")
    marker(data.get("serial"), data.get("batch"), "a")
    v2 = data["serial"] >= OTA_SERIAL
    fields = {"format", "board", "target", "layout", "serial", "batch", "slots"}
    if v2:
        fields.add("vendor_info")
        vendor = data.get("vendor_info")
        require(type(vendor) is dict and vendor.keys() == {"ENDC", "length", "sha256"}
                and type(vendor["length"]) is int and 0 < vendor["length"] <= VENDOR_LIMIT
                and type(vendor["ENDC"]) is str and re.fullmatch(ENDC, vendor["ENDC"])
                and type(vendor["sha256"]) is str and re.fullmatch("[0-9a-f]{64}", vendor["sha256"]),
                "bad signed vendor_info")
    require(data.keys() == fields and data["board"] == upgrade.BOARD and data["target"] == upgrade.TARGET
            and data["layout"] == mtdpolicy.AB256_SHA256 and type(data["slots"]) is dict
            and data["slots"].keys() == {"a", "b"}, "wrong board, layout or release fields")
    require(data["format"] == (FORMAT_V2 if v2 else FORMAT), "wrong release format")
    require(raw == (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"),
            "noncanonical release manifest")
    pairs = slot_pairs()
    parts = mtdpolicy.geometry()
    for slot in "ab":
        desc = data["slots"][slot]
        require(type(desc) is dict and desc.keys() == {"kernel", "preinit", "root_sha256",
                "root_lebs", "data_lebs", "regions"}, "wrong slot fields")
        require(all(isinstance(desc[key], str) and re.fullmatch("[a-f0-9]{64}", desc[key])
                    for key in ("kernel", "preinit", "root_sha256")), "bad slot pin")
        count = desc["root_lebs"]
        require(type(count) is int and 24 <= count <= 32 and type(desc["data_lebs"]) is int
                and desc["data_lebs"] == 940 - count and count == data["slots"]["a"]["root_lebs"],
                "bad slot size")
        rows = desc["regions"]
        require(type(rows) is list and len(rows) == 16, "bad region list")
        for (base, pair), row in zip(pairs.items(), rows, strict=True):
            n = pair[slot == "b"]
            label, offset, size = parts[n]
            require(type(row) is dict and row.keys() ==
                    {"name", "label", "mtd", "offset", "capacity", "length", "sha256", "kind"}
                    and all(type(row[k]) is int for k in ("mtd", "offset", "capacity", "length"))
                    and (row["mtd"], row["label"], row["offset"], row["capacity"]) ==
                    (n, label, offset, size) and 0 < row["length"] <= size and
                    isinstance(row["sha256"], str) and re.fullmatch("[0-9a-f]{64}", row["sha256"]),
                    "bad AB256 region: " + label)
            if base in SYSTEM:
                require(row["kind"] == "system" and row["name"] == SYSTEM[base] and
                        (base != "rootfs_sig" or row["length"] == 3680), "bad system row")
            elif v2 and row["kind"] == "payload":
                require(_payload_region(row["name"]) == base, "payload mapped to wrong partition")
            else:
                require(row["kind"] == ("clone" if v2 else "pinned") and row["name"] == base
                        and row["length"] == size, "bad whole-partition source")
    a, b = data["slots"]["a"], data["slots"]["b"]
    require(a["root_sha256"] != b["root_sha256"], "slot-specific logical roots required")
    for x, y in zip(a["regions"], b["regions"], strict=True):
        if x["kind"] == "system":
            require(x["sha256"] != y["sha256"], "identical slot payloads")
        else:
            require(all(x[k] == y[k] for k in ("kind", "name", "length", "sha256")),
                    "inconsistent shared partition source")
    return data


def _extra(data):
    if data["format"] == FORMAT:
        return None
    return {base: {k: r[k] for k in ("name", "length", "sha256")}
            for base, r in zip(ORDER, data["slots"]["a"]["regions"], strict=True)
            if r["kind"] == "payload"}


def _files(data):
    for slot in "ab":
        for row in data["slots"][slot]["regions"][14:11:-1]:
            yield slot + "/" + row["name"], row
    for row in data["slots"]["a"]["regions"]:
        if row["kind"] == "payload":
            yield "payload/" + row["name"], row


def _tree_names(directory, data):
    names = ["a", "b", "manifest.json", "manifest.sig"]
    if data["format"] == FORMAT_V2:
        names.append("vendor_info")
    for slot in "ab":
        _members(directory / slot, abupdate.NAMES)
    extra = [r["name"] for r in data["slots"]["a"]["regions"] if r["kind"] == "payload"]
    if extra:
        names.append("payload")
        _members(directory / "payload", extra)
    _members(directory, names)


def _read_metadata(directory, public, pin):
    mtdpolicy.private_dir(directory)
    raw = _read(directory / "manifest.json", LIMIT)
    sig = _read(directory / "manifest.sig", 256)
    data = _metadata(raw, sig, public, pin)
    _tree_names(directory, data)
    vendor = None
    if data["format"] == FORMAT_V2:
        vendor = _read(directory / "vendor_info", VENDOR_LIMIT)
        require(vendor_metadata(vendor) == data["vendor_info"], "changed vendor_info")
    return raw, sig, data, vendor


def _transfer(source, dest, length, digest=None):
    remaining = length
    while remaining:
        block = source.read(min(1 << 20, remaining))
        require(block, "short OTA member")
        dest.write(block)
        if digest is not None:
            digest.update(block)
        remaining -= len(block)


class _SingleGzip(io.RawIOBase):
    """Inflate one bounded member, including its CRC/ISIZE, and require wire EOF."""
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.decoder = zlib.decompressobj(31)
        self.length = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        if not buffer:
            return 0
        while not self.decoder.eof:
            part = self.decoder.unconsumed_tail or self.source.read(65536)
            try:
                chunk = self.decoder.decompress(part, len(buffer))
            except zlib.error as err:
                raise ValueError("invalid OTA gzip data or checksum") from err
            require(part or chunk or self.decoder.eof, "truncated OTA gzip stream")
            if self.decoder.eof:
                require(not self.decoder.unused_data and not self.source.read(1),
                        "trailing data or multiple OTA gzip members")
            self.length += len(chunk)
            require(self.length <= OTA_LIMIT, "expanded OTA archive too large")
            if chunk:
                buffer[:len(chunk)] = chunk
                return len(chunk)
        return 0


def _transport(source):
    if source.peek(2)[:2] == b"\x1f\x8b":
        return io.BufferedReader(_SingleGzip(source))
    return nullcontext(source)


@contextmanager
def _release_tree(source, public, pin):
    if stat.S_ISDIR(source.lstat().st_mode):
        yield source, _read_metadata(source, public, pin)
        return
    with (upgrade.regular(source, OTA_LIMIT) as wire, _transport(wire) as stream,
          tempfile.TemporaryDirectory(dir=WORK) as name):
        before = os.fstat(wire.fileno())
        raw = upgrade.read_member(stream, "manifest.json", LIMIT)
        sig = upgrade.read_member(stream, "manifest.sig", 256)
        data = _metadata(raw, sig, public, pin)
        require(data["format"] == FORMAT_V2, "expected v2 OTA archive")
        vendor = upgrade.read_member(stream, "vendor_info", VENDOR_LIMIT)
        require(vendor_metadata(vendor) == data["vendor_info"], "changed OTA vendor_info")
        tree = Path(name).resolve()
        install.put(tree / "vendor_info", vendor, 0o600)
        install.put(tree / "manifest.json", raw, 0o600)
        install.put(tree / "manifest.sig", sig, 0o600)
        for relative, row in _files(data):
            length = row["length"]
            require(stream.read(512) == upgrade.header(relative, length, row["capacity"]),
                    "wrong OTA member name, type, order or size: " + relative)
            dest = tree / relative
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            with dest.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                _transfer(stream, out, length)
            pad = -length % 512
            require(stream.read(pad) == bytes(pad), "dirty or short OTA padding")
        require(stream.read(1025) == bytes(1024), "bad OTA trailer")
        after = os.fstat(wire.fileno())
        require(os.path.samestat(after, source.lstat()) and before.st_ctime_ns == after.st_ctime_ns,
                "changed OTA archive")
        yield tree, (raw, sig, data, vendor)


def _authenticate_tree(directory, meta):
    raw, sig, data, vendor = meta
    pieces = {slot: [] for slot in "ab"}
    for name, row in _files(data):
        with _private_file(directory / name, row["capacity"]) as stream:
            require(os.fstat(stream.fileno()).st_size == row["length"], "changed slot payload size")
            if row["kind"] == "system":
                content = stream.read(row["length"])
                digest = fullimage.sha(content)
                pieces[name[0]].append(content)
            else:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            require(digest == row["sha256"], "changed slot payload: " + name)
    _tree_names(directory, data)
    require(raw == _read(directory / "manifest.json", LIMIT) and
            sig == _read(directory / "manifest.sig", 256) and
            (vendor is None or vendor == _read(directory / "vendor_info", VENDOR_LIMIT)), "changed release")
    return raw, data, [abupdate.Bundle(slot, *pieces[slot]) for slot in "ab"]


def authenticate(directory, public, pin):
    with _release_tree(directory, public, pin) as (tree, meta):
        return _authenticate_tree(tree, meta)


def _write_tar(out, directory, meta):
    raw, sig, data, vendor = meta
    upgrade.write_member(out, "manifest.json", raw, LIMIT)
    upgrade.write_member(out, "manifest.sig", sig, 256)
    upgrade.write_member(out, "vendor_info", vendor, VENDOR_LIMIT)
    for relative, row in _files(data):
        length = row["length"]
        with _private_file(directory / relative, row["capacity"]) as stream:
            require(os.fstat(stream.fileno()).st_size == length, "changed source size")
            out.write(upgrade.header(relative, length, row["capacity"]))
            digest = hashlib.sha256()
            _transfer(stream, out, length, digest)
            require(digest.hexdigest() == row["sha256"], "changed source: " + relative)
            out.write(bytes(-length % 512))
    out.write(bytes(1024))
    require(out.tell() <= OTA_LIMIT, "OTA archive too large")


def pack(directory, public, pin, output, *, compressed=True):
    """Wrap the signed tree as one gzip member containing canonical USTAR."""
    meta = _read_metadata(directory, public, pin)
    require(meta[2]["format"] == FORMAT_V2, "OTA archives require a v2 release")
    parent = mtdpolicy.private_dir(output.parent)
    require(not output.is_relative_to(directory) and not os.path.lexists(output), "unsafe OTA output")
    with tempfile.TemporaryDirectory(dir=parent) as name:
        temp = Path(name) / "ota"
        with temp.open("xb") as wire:
            os.fchmod(wire.fileno(), 0o600)
            with (gzip.GzipFile(filename="", fileobj=wire, mode="wb", compresslevel=6, mtime=0)
                  if compressed else nullcontext(wire)) as out:
                _write_tar(out, directory, meta)
            require(wire.tell() <= OTA_LIMIT, "compressed OTA archive too large")
            wire.flush()
            os.fsync(wire.fileno())
        _tree_names(directory, meta[2])
        os.link(temp, output)
    return pin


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


def _deliver(stage, destination, pin, bootstrap=None):
    receipt = destination.with_name(destination.name + ".pin")
    with ExitStack() as undo:
        fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        undo.callback(receipt.unlink)
        with os.fdopen(fd, "w") as stream:
            stream.write(pin + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        require(not os.path.lexists(destination), "release destination changed")
        if bootstrap:
            source, output = bootstrap
            require(not os.path.lexists(output), "bootstrap output exists")
            source.rename(output)
            undo.callback(output.rename, source)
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
            for dest, blob in zip(abupdate.NAMES, item.bundle.parts(), strict=True):
                install.put(sub / dest, blob, 0o600)
        if vendor_info is not None:
            install.put(stage / "vendor_info", vendor_info, 0o600)
        if files:
            (stage / "payload").mkdir(mode=0o700)
            for filename, blob in files.items():
                install.put(stage / "payload" / filename, blob, 0o600)
        install.put(stage / "manifest.json", raw, 0o600)
        install.put(stage / "manifest.sig", sig, 0o600)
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
            if row["kind"] in ("clone", "pinned"):
                if row["kind"] == "pinned":
                    require(row["sha256"] == baseline[base], "foreign legacy clone source")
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


def verify_archived(directory, public, pin, backup):
    """Verify a historical v1 artifact and return its signed metadata for a read-only audit."""
    from . import abbuild, native
    from .full import inputs
    _profile()
    meta = _read_metadata(directory, public, pin)
    require(meta[2]["format"] == FORMAT, "expected an archived v1 release")
    _, data, bundles = _authenticate_tree(directory, meta)
    pins = pins_from_backup(backup)
    _check_mapping(data, bundles, pins)
    abbuild.cross_check(directory, public, pin, pins, data)
    # The signed boot, kernel, root certificates and UBI were checked by the
    # device verifier. Check the identity inside each signed root against the
    # independent key and marker, without substituting today's service scripts.
    key = upgrade.read(public, 4096)
    accounts = []
    for bundle in bundles:
        expected = {
            "etc/rg500l/model": (MODEL, 0o600),
            "etc/rg500l/release": (marker(data["serial"], data["batch"], bundle.slot), 0o444),
            "etc/rg500l/maintenance.pub": (key, 0o444),
        }
        with upgrade.memory(ubi.payload(ubi.root_volume(bundle.media))) as fd:
            index = inputs._entries(fd, (*expected, "etc/shadow"))
            for name, (value, mode) in expected.items():
                inputs._file(index, name)
                require(index[name][0] == stat.filemode(stat.S_IFREG | mode) and
                        inputs._read(fd, name, len(value)) == value, "wrong archived identity: " + name)
            accounts.append(native.release_shadow(fd, index))
    require(accounts[0] == accounts[1], "different archived factory accounts")
    return data


def verify(directory, public, pin, backup, *, previous=None):
    _profile()
    with _release_tree(directory, public, pin) as (tree, meta):
        raw, data, bundles = _authenticate_tree(tree, meta)
        baseline = pins_from_backup(backup)
        pins = _clone_pins(baseline, public, data["serial"], previous)
        extra = _check_mapping(data, bundles, pins)
        from . import abbuild
        def inspect(bundle, public, expected):
            return abbuild.inspect(bundle, public, expected, data["slots"][bundle.slot], pins, extra)
        release = _check_contents(raw, data, bundles, public, pins, inspect)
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
        from kernel import trial
        from .full import inputs
        volume = ubi.root_volume(upgrade.read(backup / "mtd42", ubi.ROOT_LIMIT))
        require(fullimage.sha(volume) == trial.B_VOLUME, "foreign AB256 vendor_info root")
        with upgrade.memory(ubi.payload(volume)) as fd:
            name = "etc/vendor_info"
            inputs._file(inputs._entries(fd, (name,)), name, maximum=VENDOR_LIMIT)
            raw = inputs._read(fd, name, VENDOR_LIMIT)
    vendor_metadata(raw)
    return raw


def build(package, accepted, backup, public, secret, directory, serial=8, *, payloads=(), previous=None,
          vendor_info=None):
    _profile()
    batch = secrets.token_hex(16)
    marker(serial, batch, "a")
    release_password()
    parent = mtdpolicy.private_dir(directory.parent)
    require(not os.path.lexists(directory) and not os.path.lexists(directory.with_name(directory.name + ".pin")),
            "release exists")
    require(secret != public and secret.parent != directory, "unsafe key path")
    _read(secret, 4096)
    upgrade.check_signature(b"AB256\n", upgrade.sign(b"AB256\n", secret), public)
    refs = abhealth.references(package, accepted, backup)
    require(refs[1:] == (abupdate.A_VOLUME, abhealth.KERNEL), "wrong approved baseline")
    baseline = pins_from_backup(backup)
    pins = _clone_pins(baseline, public, serial, previous)
    files = _read_payloads(serial, payloads)
    require(serial >= OTA_SERIAL or vendor_info is None, "vendor_info requires a v2 release")
    vendor = _vendor_input(backup, vendor_info) if serial >= OTA_SERIAL else None
    old, squash, _ = dual.components(package)
    from . import abbuild, native
    shadow = native.candidate_shadow(squash)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        pair = abbuild.assemble(tmp, old, squash, public, serial, batch, shadow, baseline, refs, backup)
        stage = tmp / "release"
        pin = publish(stage, public, secret, serial, batch, pair, pins, files, vendor_info=vendor)
        if serial >= OTA_SERIAL:
            archive = tmp / "release.ota"
            pack(stage, public, pin, archive)
            stage = archive
        del files
        release = verify(stage, public, pin, backup, previous=previous)
        bootstrap = parent / "bootstrap"
        if serial == 8:
            require(not os.path.lexists(bootstrap), "bootstrap output exists")
            abbuild.bootstrap(tmp, old, pair, refs, public, secret, pin, pins, backup, batch)
            from . import abseed
            abseed.verify_bootstrap(tmp, release, public, pin, backup, refs)
        _deliver(stage, directory, pin, (tmp / "bootstrap", bootstrap) if serial == 8 else None)
    return pin


def materialize(release, slot, seed, output):
    """Use only a preverified pair and a non-recursive local cache."""
    from . import abmedia
    from .full import inputs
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
        key = inputs._read(fd, "etc/rg500l/maintenance.pub", 4096)
    with tempfile.TemporaryDirectory(dir=seed.parent) as name:
        pub = Path(name) / "key"
        install.put(pub, key, 0o600)
        raw, _, contents = authenticate(cache, pub, fullimage.sha(msg))
        require(raw == msg and all(c.bundle == b for c, b in zip(pair, contents, strict=True)),
                "wrong repair cache")
    return abmedia.materialize(candidate.bundle, seed, output)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("build", allow_abbrev=False)
    for key in ("package", "accepted", "backup", "public", "secret"):
        create.add_argument(key, type=Path)
    create.add_argument("output", type=Path, help="serial 8/9 release directory or serial 10+ OTA file")
    create.add_argument("--serial", type=int, default=8)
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
    check.add_argument("--archived", action="store_true",
                       help="verify a historical v1 artifact against its signature, both inner images and same-unit capture")
    for command in (create, check):
        command.add_argument("--clone-from", nargs=2, metavar=("RELEASE", "MANIFEST_SHA256"),
                             help="previously installed signed source for clone pins (defaults to the same-unit capture)")
    args = parser.parse_args()
    try:
        if args.command == "build":
            pin = build(args.package.absolute(), args.accepted.absolute(), args.backup.absolute(),
                        args.public.absolute(), args.secret.absolute(), args.output.absolute(), args.serial,
                        payloads=args.payload, previous=args.clone_from, vendor_info=args.vendor_info)
            print("RELEASE_PIN=" + pin)
        elif args.command == "pack":
            print("RELEASE_PIN=" + pack(args.directory.absolute(), args.public.absolute(), args.pin,
                                        args.output.absolute()))
        else:
            require(re.fullmatch("[0-9a-f]{64}", args.pin), "bad independent pin")
            require(os.environ.get("RG_AB_BACKUP"), "RG_AB_BACKUP required")
            release_args = (args.directory.absolute(), args.public.absolute(), args.pin,
                            Path(os.environ["RG_AB_BACKUP"]).absolute())
            if args.archived:
                require(args.clone_from is None, "archived v1 has fixed same-unit pins")
                data = verify_archived(*release_args)
                print("PASS archived AB256 v1", data["serial"], data["batch"], args.pin)
            else:
                data, _ = verify(*release_args, previous=args.clone_from)
                print("PASS AB256 release", data["serial"], data["batch"], args.pin)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise SystemExit(f"STOP: {err}") from None


if __name__ == "__main__":
    main()
