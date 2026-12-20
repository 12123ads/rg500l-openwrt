"""Bounded, link-safe host file reads and anonymous in-memory inputs."""
from contextlib import contextmanager
import os
import stat
import zlib

from kernel.mtk import require
from . import WORK

HOST = WORK / "openwrt/staging_dir/host/bin"


def directory(path):
    require(path.is_dir() and path.absolute() == path.resolve(strict=True),
            "expected directory without links or traversal")
    return path


@contextmanager
def regular(path, limit):
    directory(path.parent)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"unsafe file: {path.name}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        actual = os.fstat(f.fileno())
        require(os.path.samestat(info, actual) and 0 < actual.st_size <= limit,
                f"changed or invalid size: {path.name}")
        yield f


def read(path, limit):
    with regular(path, limit) as f:
        data = f.read(limit + 1)
        require(0 < len(data) <= limit, f"size changed: {path.name}")
        return data


@contextmanager
def memory(data):
    """Give host tools seekable anonymous inputs without unpacking to disk."""
    with os.fdopen(os.memfd_create("rg500l"), "w+b") as f:
        f.write(data)
        f.seek(0)
        yield f.fileno()


def proc(fd):
    return f"/proc/self/fd/{fd}"


def inflate(data, limit):
    stream = zlib.decompressobj(31)
    raw = stream.decompress(data, limit + 1)
    require(stream.eof and not stream.unused_data and len(raw) <= limit, "invalid gzip stream")
    return raw
