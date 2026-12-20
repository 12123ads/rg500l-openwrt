"""SquashFS listing and bounded reads through the locked unsquashfs."""
import os
import re
import resource
import subprocess

from kernel.mtk import require
from . import ubi, upgrade

MIN_DATA_PEBS = 128


def check_space(length):
    require(0 < length <= ubi.ROOT_LIMIT, "invalid root length")
    root_blocks = (length + ubi.LEB - 1)//ubi.LEB
    master = (1 << 30) // ubi.PEB
    reserve = (master * 20 + 1023)//1024 + 2 + 1 + 1
    data_blocks = ubi.ROOT_LIMIT//ubi.PEB - reserve - root_blocks
    require(data_blocks >= MIN_DATA_PEBS, "insufficient rootfs_data or bad-block reserve")
    return data_blocks


def _tool(name):
    local = upgrade.HOST / name
    if local.is_file():
        return str(local)
    from shutil import which
    found = which(name)
    require(found, f"{name} is required")
    return found


def _entries(fd, paths):
    """Type, size and link target of every path, without extracting.

    The locked unsquashfs prints ancestors as well; only exact relative names
    are kept.  A missing path simply has no entry.
    """
    result = subprocess.run(
        [_tool("unsquashfs4"), "-processors", "1", "-strict-errors",
         "-no-wildcards", "-ll", upgrade.proc(fd), *paths],
        pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    require(result.returncode == 0, "cannot list the SquashFS")
    prefix = "squashfs-root/"
    entries = {}
    for line in result.stdout.decode("utf-8", "surrogateescape").splitlines():
        fields = line.split(None, 5)
        require(len(fields) == 6 and re.fullmatch(r"[-dl][-rwxsStT]{9}", fields[0]),
                "unexpected SquashFS listing")
        mode, _, size, _, _, rest = fields
        target = None
        if " -> " in rest:
            rest, target = rest.split(" -> ", 1)
        if rest == prefix.rstrip("/"):
            continue
        require(rest.startswith(prefix), "unexpected SquashFS path")
        name = rest[len(prefix):]
        require(name not in entries and re.fullmatch(r"[0-9]+", size),
                "duplicate or invalid SquashFS entry")
        entries[name] = (mode, int(size), target)
    return entries


def _file(entries, name, *, executable=False, minimum=1, maximum=None):
    info = entries.get(name)
    require(info is not None, f"missing {name}")
    mode, size, target = info
    require(mode[0] == "-" and target is None, f"not a regular file: {name}")
    require(size >= minimum, f"empty or short {name}")
    require(maximum is None or size <= maximum, f"oversized {name}")
    require(not executable or mode[3] == "x", f"not executable: {name}")
    return size


def _link(entries, name, target):
    info = entries.get(name)
    require(info is not None and info[0][0] == "l" and info[2] == target,
            f"unexpected {name} link")


def _read(fd, name, limit):
    """One bounded ``unsquashfs -cat`` into a private anonymous file."""
    with upgrade.memory(b"") as out:
        def cap():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        result = subprocess.run(
            [_tool("unsquashfs4"), "-processors", "1", "-strict-errors",
             "-no-wildcards", "-cat", upgrade.proc(fd), name],
            pass_fds=(fd,), stdout=out, stderr=subprocess.DEVNULL, timeout=30,
            preexec_fn=cap)
        require(result.returncode == 0, f"cannot read {name}")
        size = os.fstat(out).st_size
        require(0 < size <= limit, f"invalid {name}")
        return os.pread(out, size, 0)
