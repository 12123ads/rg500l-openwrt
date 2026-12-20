"""Build a private, dependency-checked modem runtime from the signed A volume."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import tempfile

from . import PRIVATE, TOP
from .ubi import original, payload
from kernel.mtk import require

SERVICES = ("nvram_daemon", "ccci_fsd", "ccci_mdinit", "mtk_netagent", "ql_netd",
            "ql_ril_service", "atci_service", "atcid", "mipc_submonitor")
CLIENTS = ("mipc_wan_cli", "ql_datacall")
LOADER = "lib/ld-musl-aarch64.so.1"
TOOLS = ("bin/sh", "bin/echo", "bin/cat", "bin/grep", "bin/chmod", "usr/bin/awk", "sbin/uci",
         "sbin/ifconfig", "sbin/ip")
DATA = ("etc/config/netagent", "etc/config/usb",
        "etc/default_apn.json", "etc/default_supl_apn.json", "usr/lib/libtrm.so")
RUNTIME = PRIVATE / "vendor"


def target(name, link):
    """Resolve a link in the guest root. Never follow it on the host."""
    joined = posixpath.join(posixpath.dirname(name), link)
    resolved = posixpath.normpath(joined).lstrip("/")
    require(resolved and ".." not in PurePosixPath(resolved).parts, "unsafe link")
    return resolved


def closure(root, out):
    entries = {}
    pending = [(f"usr/bin/{s}", "service") for s in SERVICES]
    pending.extend((f"usr/bin/{s}", "client") for s in CLIENTS)
    pending.extend((name, "helper") for name in TOOLS)
    pending.extend((name, "runtime") for name in DATA)
    pending.append((LOADER, "loader"))
    while pending:
        name, reason = pending.pop()
        if name in entries:
            continue
        path = root / name
        require(not name.startswith("/") and ".." not in Path(name).parts
                and path.parent.resolve() == path.parent and not name.endswith(".ko"),
                f"unsafe input {name}")
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            resolved = target(name, os.readlink(path))
            entries[name] = {"link": resolved, "role": reason}
            dest.symlink_to(posixpath.relpath(resolved, posixpath.dirname(name)))
            pending.append((resolved, "link target"))
            continue
        require(path.is_file(), f"missing modem input {name}")
        blob = path.read_bytes()
        needed = []
        mode = 0o644
        if blob.startswith(b"\x7fELF"):
            require(blob[4:6] == b"\x02\x01" and blob[18:20] == b"\xb7\x00", f"ABI: {name}")
            elf = subprocess.check_output(["readelf", "-dW", "-l", path],
                                          env={**os.environ, "LC_ALL":"C"}, text=True)
            for interp in re.findall(r"Requesting program interpreter: (.*?)\]", elf):
                require(interp == "/" + LOADER, "unexpected loader")
            for lib in re.findall(r"\(NEEDED\).*?\[(.*?)\]", elf):
                require(re.fullmatch(r"[A-Za-z0-9_.+-]+", lib) and lib not in (".",".."), "bad SONAME")
                candidate = next((f"{dir_}/{lib}" for dir_ in ("lib", "usr/lib", "usr/lib64")
                                  if os.path.lexists(root / dir_ / lib)), None)
                require(candidate, f"{name} needs {lib}")
                pending.append((candidate, "library"))
                needed.append(candidate)
            mode = 0o755
        else:
            require(name in DATA, f"expected ELF: {name}")
        dest.write_bytes(blob)
        dest.chmod(mode)
        entries[name] = dict(role=reason, needed=needed, bytes=len(blob),
                             sha256=hashlib.sha256(blob).hexdigest())
    for name in entries:
        p = (out / name).resolve(strict=True)
        require(p.is_relative_to(out) and p.is_file(), "invalid vendor link")
    for d in ("dev", "proc", "sys", "tmp", "mnt/vendor", "etc/quectel", "customer", "data"):
        (out / d).mkdir(parents=True, exist_ok=True)
    (out / "usr/lib64").symlink_to("lib")
    (out / "var").symlink_to("tmp")
    return dict(sorted(entries.items()))


def extract(image: Path, root: Path, out: Path):
    """Extract only the modem closure from a caller-supplied factory filesystem."""
    tool = TOP / ".tools/usr/bin/unsquashfs"
    subprocess.run([tool if tool.exists() else "unsquashfs", "-no-progress", "-d", root,
                    image, "usr", "lib", "bin", "sbin", "etc"], check=True,
                   stdout=subprocess.DEVNULL)
    return closure(root, out)


def build():
    volume, _ = original("a")
    with tempfile.TemporaryDirectory(dir=PRIVATE) as folder:
        temp = Path(folder)
        image, root, out = temp / "root.sqfs", temp / "system", temp / "vendor"
        image.write_bytes(payload(volume))
        manifest = extract(image, root, out)
        # Resolve the dynamic closure without launching any modem service.
        for exe in (*SERVICES, *CLIENTS):
            check = subprocess.run(["qemu-aarch64", out / LOADER, "--list",
                                    "--library-path", f"{out}/lib:{out}/usr/lib:{out}/usr/lib64",
                                    out / "usr/bin" / exe], text=True, capture_output=True, timeout=12)
            require(check.returncode == 0 and "Error" not in check.stderr,
                    f"{exe} loader: {check.stderr[:220]}")
        meta = temp / "vendor.json"
        meta.write_text(json.dumps(manifest, indent=2) + "\n")
        if RUNTIME.exists():
            RUNTIME.rename(temp / "old")
        out.rename(RUNTIME)
        meta.replace(PRIVATE / meta.name)
        print("PASS: verified runtime", len(manifest), "files and links,",
              sum(v.get("bytes",0) for v in manifest.values()), "bytes, 11 loader checks")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    build()
