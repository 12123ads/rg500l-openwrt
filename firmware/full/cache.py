"""Persistent OpenWrt cache for the public RG500L board inputs."""
from contextlib import contextmanager
import fcntl
import json
import os
import platform
import shutil
import stat
import subprocess
import time

from kernel import fetch, sourcekit
from kernel.mtk import require
from firmware import TOP, WORK, fullimage, prepare, upgrade
from . import install


def fingerprint(values):
    return fullimage.sha(json.dumps(values, sort_keys=True, separators=(",", ":")).encode())


def cache_id():
    config = (TOP / "firmware/config").read_text().splitlines()
    keys = [line for line in config if not line.startswith(
        ("CONFIG_PACKAGE_", "CONFIG_KERNEL_", "CONFIG_BUSYBOX_"))]
    host = subprocess.check_output(["cc", "--version"], text=True).splitlines()[0]
    return fingerprint([1, platform.machine(), platform.libc_ver(), host, prepare.SOURCES, keys,
                        sourcekit.digest(TOP / "firmware/target/target.mk")])


def secure(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = upgrade.directory(path).stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "model workspace must be private")
    return path


@contextmanager
def locked():
    WORK.mkdir(parents=True, exist_ok=True)
    base = upgrade.directory(WORK) / "full"
    base.mkdir(mode=0o700, exist_ok=True)
    token = cache_id()
    folder = secure(upgrade.directory(base) / ("run-model-" + token[:16]))
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        marker = folder / "model-cache"
        if not marker.exists():
            require(not any(folder.iterdir()), "unidentified cache directory")
            install.put(marker, token.encode(), 0o600)
        require(upgrade.read(marker, 64) == token.encode(), "incorrect cache key")
        yield folder
    finally:
        os.close(fd)


def sync_sources(folder):
    src = folder / "src"
    src.mkdir(exist_ok=True)
    upgrade.directory(src)
    manifest = sourcekit.manifest()
    # Only the generated work directory survives a source deletion.
    for entry in src.iterdir():
        if entry.name == "work":
            upgrade.directory(entry)
            continue
        for p in ([entry] if not entry.is_dir() else [entry, *entry.rglob("*")]):
            require(not p.is_symlink(), "symlink in source cache")
            if p.is_file() and p.relative_to(src).as_posix() not in manifest:
                p.unlink()
    for name, digest in manifest.items():
        source, dst = TOP / name, src / name
        mode = 0o755 if source.stat().st_mode & 0o111 else 0o644
        if not dst.is_file() or sourcekit.digest(dst) != digest or stat.S_IMODE(dst.stat().st_mode) != mode:
            install.put(dst, source.read_bytes(), mode)
            fetch.check(dst, digest)
    pins = src / "work/firmware/pins"
    pins.mkdir(parents=True, exist_ok=True)
    upgrade.directory(pins)
    for name, (_, digest) in prepare.SOURCES.items():
        original = WORK / "pins" / (name + ".tar.gz")
        dest = pins / original.name
        if original.is_file() and not original.is_symlink() and not dest.exists():
            fetch.check(original, digest)
            shutil.copyfile(original, dest)
    return manifest


def environment(folder, jobs):
    env = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "HOME", "TERM") if k in os.environ}
    env.update(TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C",
               SOURCE_DATE_EPOCH=str(fullimage.EPOCH), JOBS=str(jobs),
               DOWNLOAD_MIRROR=(WORK / "openwrt/dl").as_uri() + ";https://sources.openwrt.org",
               RG_FULL_PROFILE="aonly", RELEASE_PUBLIC=str(folder / "release.pub"),
               RG_MODEL_BASE="1")
    return env


def base_inputs(manifest):
    return {k: v for k, v in manifest.items() if k.startswith((
        "firmware/target/", "firmware/packages/", "kernel/src/", "kernel/patches/",
        "kernel/clock/", "firmware/full/procd-failure.patch", "firmware/full/luci.patch"))
        or k in ("firmware/config", "firmware/prepare.py", "firmware/board.sh",
                 "firmware/split.py", "firmware/full/modelbase.py")
        or k.endswith((".dts", ".dtsi", "mt6890-usb.h"))}


def snapshot(root):
    entries = {}
    for p in upgrade.directory(root).rglob("*"):
        info = p.lstat()
        if stat.S_ISLNK(info.st_mode):
            value = os.readlink(p)
        elif stat.S_ISREG(info.st_mode):
            value = sourcekit.digest(p)
        else:
            require(stat.S_ISDIR(info.st_mode), "unexpected device node in staged root")
            value = ""
        entries[p.relative_to(root).as_posix()] = (info.st_mode, value)
    return fingerprint(entries)


def compile_base(folder, manifest, jobs):
    src = folder / "src"
    tree = src / "work/firmware/openwrt"
    root = tree / "build_dir" / install.TARGET / "root-mediatek"
    state = folder / "base.json"
    current = base_inputs(manifest)
    previous = json.loads(upgrade.read(state, 8 << 20)) if state.exists() else {}
    if previous.get("inputs") == current:
        require(snapshot(root) == previous["root"] and
                sourcekit.digest(tree / ".config") == previous["config"],
                "base cache changed outside model build")
        print("PASS: cached OpenWrt root and toolchain", flush=True)
        return
    started = time.monotonic()
    env = environment(folder, jobs)
    state.unlink(missing_ok=True)
    previous_inputs = previous.get("inputs", {})
    changed = {p for p in current.keys() | previous_inputs.keys()
               if current.get(p) != previous_inputs.get(p)}
    packages = ("rg500l-modem", "luci-app-rg500l")
    if previous and all(p.startswith("firmware/packages/") for p in changed):
        require(snapshot(root) == previous["root"] and
                sourcekit.digest(tree / ".config") == previous["config"], "base cache was modified")
        for name in packages:
            if not any(p.startswith("firmware/packages/" + name + "/") for p in changed):
                continue
            target = upgrade.directory(tree / "package" / name)
            source = upgrade.directory(src / "firmware/packages" / name)
            subprocess.run(["rsync", "-rcpl", "--delete", str(source) + "/", target], check=True)
            subprocess.run(["make", "-C", tree, "package/" + name + "/clean"], env=env,
                           umask=0o022, check=True)
    elif tree.exists():
        upgrade.directory(tree)
        # Only the generated board subtree and local packages belong to this layer.
        for name in ("target/linux/mediatek/mt6890", "package/rg500l-modem",
                     "package/luci-app-rg500l"):
            directory = tree / name
            if directory.exists():
                shutil.rmtree(upgrade.directory(directory))
        (tree / ".config").unlink(missing_ok=True)
    if not previous or not all(p.startswith("firmware/packages/") for p in changed):
        subprocess.run(["python3", "-B", "-m", "firmware.prepare"], cwd=src, env=env,
                       umask=0o022, check=True)
    for goal in ("download", "world"):
        subprocess.run(["make", "-C", tree, "-j" + str(jobs), goal], env=env,
                       umask=0o022, check=True)
    require(not any((tree / "files").iterdir()), "unexpected base overlay")
    require(not any(os.path.lexists(root / name) for name in
                    ("etc/dropbear/authorized_keys", "etc/rg500l/usb0", "opt/rg500l/vendor")),
            "unexpected device data in build cache")
    record = dict(inputs=current, root=snapshot(root), config=sourcekit.digest(tree / ".config"))
    install.put(state, json.dumps(record, sort_keys=True).encode(), 0o600)
    print(f"PASS: OpenWrt base built in {time.monotonic() - started:.1f}s", flush=True)


