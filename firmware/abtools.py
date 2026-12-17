"""Private musl utilities for rebuilding the inactive slot's configuration."""
from pathlib import Path
import re
import subprocess
import tempfile

from kernel.mtk import require
from . import WORK, image, ubiprobe, upgrade
from .full.install import TARGET

PREFIX = "usr/lib/rg-ab"
PROGRAMS = ("mkfs.ubifs", "ubinize")


def arm64(data):
    require(data[:7] == b"\x7fELF\x02\x01\x01" and data[18:20] == b"\xb7\x00",
            "expected little-endian ELF64 AArch64")


def files():
    cc, env = ubiprobe.toolchain()
    target = image.TREE / "staging_dir" / TARGET
    runtime = cc.parent.parent / "lib"
    programs = image.TREE / "build_dir" / TARGET / "mtd-utils-2.3.1/ipkg-install/usr/sbin"
    pending = {name: programs / name for name in PROGRAMS}
    result = {}
    seen = set()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        while pending:
            name, path = pending.popitem()
            seen.add(name)
            arm64(upgrade.read(path.resolve(), 32 << 20))
            info = subprocess.check_output(["readelf", "-dW", path], env=env, timeout=10)
            require(b"(RPATH)" not in info and b"(RUNPATH)" not in info, "embedded library path")
            for dep in re.findall(rb"\(NEEDED\).*?\[(.*?)\]", info):
                lib = dep.decode("ascii")
                require(re.fullmatch(r"lib[\w.+-]+", lib), "unsafe library dependency")
                if lib in seen or lib in pending:
                    continue
                if lib in ("libc.so", "libgcc_s.so.1"):
                    pending[lib] = runtime / lib
                else:
                    (pending[lib],) = [d / lib for d in (target / "usr/lib", target / "lib")
                                       if (d / lib).is_file()]
            # Both are already shipped by the root toolchain.
            if name in ("libc.so", "libgcc_s.so.1"):
                continue
            stripped = Path(tmp) / name
            subprocess.run([env["CROSS_COMPILE"] + "strip", "--strip-unneeded", "-o", stripped,
                            path], env=env, check=True, timeout=15)
            program = name in PROGRAMS
            dest = f"{PREFIX}/{'bin' if program else 'lib'}/{name}"
            result[dest] = upgrade.read(stripped, 4 << 20), 0o755 if program else 0o644
    return result
