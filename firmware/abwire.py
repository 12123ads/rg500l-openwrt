"""Read, authenticate and pack the canonical AB256 archive."""
from contextlib import contextmanager, nullcontext
import gzip
import hashlib
import io
import os
from pathlib import Path
import stat
import tempfile
import zlib

from kernel.mtk import require
from . import WORK, abmedia, fullimage, mtdpolicy, upgrade
from .abrecord import (FORMAT_V2, OTA_LIMIT, VENDOR_LIMIT, LIMIT, vendor_metadata, _metadata, _files)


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


def _tree_names(directory, data):
    names = ["a", "b", "manifest.json", "manifest.sig"]
    names.append("vendor_info")
    for slot in "ab":
        _members(directory / slot, abmedia.NAMES)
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
        upgrade.put(tree / "vendor_info", vendor, 0o600)
        upgrade.put(tree / "manifest.json", raw, 0o600)
        upgrade.put(tree / "manifest.sig", sig, 0o600)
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
            vendor == _read(directory / "vendor_info", VENDOR_LIMIT), "changed release")
    return raw, data, [abmedia.Bundle(slot, *pieces[slot]) for slot in "ab"]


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
