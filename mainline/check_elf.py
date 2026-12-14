"""Resolve the guest programs with their own musl loader in an offline namespace."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

root = Path(sys.argv[1]).resolve()
if root != Path("/image"):
    os.execvp(
        "bwrap",
        [
            "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/lib",
            "/lib64",
            "--symlink",
            "usr/lib",
            "/lib",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            str(root),
            "/image",
            "--ro-bind",
            __file__,
            "/check.py",
            "--setenv",
            "PATH",
            "/usr/bin",
            "--setenv",
            "LANG",
            "C",
            "/usr/bin/python3",
            "-B",
            "/check.py",
            "/image",
        ],
    )


def check(p):
    data = p.read_bytes()
    compat = b"/lib/rg500l/libc.so\0" in data
    if data[:4] != b"\x7fELF" or not (compat or b"/lib/ld-musl-aarch64.so.1\0" in data):
        return
    libs = "/image/lib:/image/usr/lib"
    loader = "/image/lib/libc.so"
    if compat:
        libs = "/image/lib/rg500l:" + libs
        loader = "/image/lib/rg500l/libc.so"
    if b"/usr/lib/ebtables\0" in data:
        libs += ":/image/usr/lib/ebtables"
    r = subprocess.run(
        ["qemu-aarch64", loader, "--library-path", libs, "--list", p],
        check=False,
        capture_output=True,
        timeout=12,
    )
    if r.returncode or r.stderr:
        print(
            p.relative_to(root), r.returncode, r.stderr[:350].decode(errors="replace"), flush=True
        )
    return r.returncode == 0 and not r.stderr


with ThreadPoolExecutor(8) as pool:
    results = list(
        pool.map(check, (p for p in root.rglob("*") if not p.is_symlink() and p.is_file()))
    )
print("musl load:", results.count(True), "passed,", results.count(False), "failed")
sys.exit(False in results)
