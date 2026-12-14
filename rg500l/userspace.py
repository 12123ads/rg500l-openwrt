"""Use only version-matched AArch64 user tools. Leave vendor daemons and libraries intact."""
import hashlib
import io
import re
import tarfile
from .rootfs import require

PROGRAMS = {"uci": "sbin/uci", "ubus": "bin/ubus", "jshn": "usr/bin/jshn",
            "logd": "sbin/logread", "getrandom": "usr/bin/getrandom"}


def platform_payload(compiled, tree):
    """Make sure the built board IPK and reviewable source agree exactly."""
    ipk, = compiled.glob("rg500l-platform_*.ipk")
    with tarfile.open(ipk, "r:gz") as outer:
        archive = outer.extractfile("./data.tar.gz").read()
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as inner:
        for member in inner:
            if member.isdir():
                continue
            key = member.name.removeprefix("./")
            require(member.isfile() and key not in files, "unexpected board package entry")
            files[key] = inner.extractfile(member).read()
    source = {}
    for p in tree.rglob("*"):
        require(not p.is_symlink(), "symlink in board package")
        if p.is_file():
            source[p.relative_to(tree).as_posix()] = p.read_bytes()
    require(files == source and files, "stale board package: run make compile")
    return files


def deploy(compiled, root, *, fresh=False):
    changed = {}
    info = root / "usr/lib/opkg/info"
    for package, name in PROGRAMS.items():
        version = re.search(r"^Version: (.+)$", (info / (package + ".control")).read_text(), re.M)[1]
        require("/" + name in (info/(package + ".list")).read_text().splitlines(), name)
        ipk = compiled / f"{package}_{version}_aarch64_cortex-a53.ipk"
        with tarfile.open(ipk, 'r:gz') as outer:
            archive = outer.extractfile("./data.tar.gz").read()
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as inner:
            member = inner.getmember("./" + name)
            require(member.isfile() and member.mode & 0o111, name)
            program = inner.extractfile(member).read()
        dest = root/name
        require(dest.is_file() and not dest.is_symlink() and dest.resolve().is_relative_to(root), name)
        before = dest.read_bytes()
        if fresh:
            require(not before, name+" placeholder")
        for data in ((program,) if fresh else (before, program)):
            require(data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\xb7\0"
                    and b"/lib/ld-musl-aarch64.so.1\0" in data, "ELF ABI " + name)
        dest.write_bytes(program)
        changed[name] = dict(ipk=ipk.name, ipk_sha256=hashlib.sha256(ipk.read_bytes()).hexdigest(),
                             original=hashlib.sha256(before).hexdigest(), sha256=hashlib.sha256(program).hexdigest())
    return changed


def input_stamp():
    """Prevent a repackage from attributing stale IPKs to the current source."""
    from . import sourcekit
    recipes = ("libs/libubox", "libs/libjson-c", "libs/libnl-tiny", "utils/lua",
               "system/ubus", "system/uci", "system/ubox", "rg500l/platform")
    prefixes = ("openwrt/sources/",) + tuple("openwrt/package/"+p+"/" for p in recipes)
    inputs = ("port/rg500l.config", "port/mt6890.patch", "port/rg500l.mk",
              "port/mt6890/target.mk", "port/mt6890.mk", "scripts/compile.sh", "openwrt/include/rg-local.mk", "scripts/host.sh")
    h = hashlib.sha256()
    config = sourcekit.ROOT/"work/mt6890.config"
    if config.exists():
        h.update(config.read_bytes())
    for path in sourcekit.selected():
        if path.startswith(prefixes) or path in inputs:
            h.update(path.encode()+b"\0"+sourcekit.digest(sourcekit.ROOT/path).encode())
    return h.hexdigest()


if __name__ == "__main__":
    print(input_stamp())
