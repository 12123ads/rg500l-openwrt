"""Build only from the public source manifest. Keep the simulation keys outside it."""
import os
import shutil
import subprocess
import sys

from kernel import fetch, sourcekit
from kernel.mtk import require
from firmware import TOP, WORK


def guard():
    profile = os.environ.get("RG_FULL_PROFILE", "")
    if not profile:
        return
    if profile == "aonly":
        from firmware.fullimage import load_layout
        load_layout()
    require(profile in ("sim", "aonly"), "invalid full upgrade profile")
    require(TOP.name == "src" and TOP.parent.parent.parts[-3:] == ("work", "firmware", "full")
            and TOP.parent.name.startswith("run-") and TOP.parent.stat().st_mode & 0o077 == 0,
            "isolated full upgrade build required")
    require(WORK.resolve() == WORK and (WORK / "openwrt").resolve() == WORK / "openwrt",
            "unsafe build path")
    require(os.environ.get("RELEASE_PUBLIC") == str(TOP.parent / "release.pub")
            and "RELEASE_SECRET" not in os.environ, "expected isolated public key")


def sources(folder):
    from firmware.prepare import SOURCES

    src = folder / "src"
    for name, digest in sourcekit.manifest().items():
        dest = src / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(TOP / name, dest)
        fetch.check(dest, digest)
    pins = src / "work/firmware/pins"
    pins.mkdir(parents=True, exist_ok=True)
    for name, (_, digest) in SOURCES.items():
        archive = WORK / "pins" / (name + ".tar.gz")
        if archive.is_file() and not archive.is_symlink():
            copy = pins / archive.name
            shutil.copyfile(archive, copy)
            fetch.check(copy, digest)
    return src


def build(folder, jobs):
    # Source directories are copied into the rootfs by board.sh (cp -a).
    # Keep the 0700 boundary at folder, outside every target directory.
    old = os.umask(0o022)
    try:
        src = sources(folder)
    finally:
        os.umask(old)
    env = dict(os.environ, TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1",
               SOURCE_DATE_EPOCH="1797201928")
    for key in ("RG_FULL_PROFILE", "RELEASE_PUBLIC", "RELEASE_SECRET", "AONLY_DIR",
                "RESET_CONFIG", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "PYTHONPATH"):
        env.pop(key, None)
    # download.pl checks cached tarballs against upstream hashes before using them.
    mirror = (WORK / "openwrt/dl").as_uri() + ";https://sources.openwrt.org"
    fw_env = f"FW_ENV=SOURCE_DATE_EPOCH=1797201928 DOWNLOAD_MIRROR='{mirror}'"
    usign = WORK / "openwrt/staging_dir/host/bin/usign"
    if not usign.is_file():
        subprocess.run(["make", "firmware-prepare", fw_env], cwd=src, env=env, check=True,
                       umask=0o022)
        tree = src / "work/firmware/openwrt"
        subprocess.run(["make", "-C", tree, f"-j{jobs}", "package/system/usign/host/compile"],
                       env=dict(env, DOWNLOAD_MIRROR=mirror), check=True, umask=0o022)
        usign = tree / "staging_dir/host/bin/usign"
    secret = folder / "release.sec"
    public = folder / "release.pub"
    require(not os.path.lexists(secret) and not os.path.lexists(public), "existing signing key")
    subprocess.run([usign, "-G", "-s", secret, "-p", public], env=env, check=True)
    env.update(RG_FULL_PROFILE="sim", RELEASE_PUBLIC=str(public), JOBS=str(jobs))
    # OpenWrt requires 022 for package modes. The enclosing directory stays 0700.
    subprocess.run(["make", "firmware-build", "FW_PROFILE=management", f"FW_JOBS={jobs}", fw_env],
                   cwd=src, env=env, check=True, umask=0o022)
    subprocess.run(["bash", "firmware/sim/prepare.sh"], cwd=src, env=env, check=True, umask=0o022)
    subprocess.run([sys.executable, "-B", "-m", "firmware.sim.full", "--exercise"],
                   cwd=src, env=env, check=True)


if __name__ == "__main__":
    try:
        guard()
    except (ValueError, OSError) as exc:
        sys.exit(f"STOP: {exc}")
