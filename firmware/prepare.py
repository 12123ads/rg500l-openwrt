"""Fetch an immutable OpenWrt checkout and local feed trees, separate from device data."""
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from kernel.fetch import check
from . import HERE, WORK, TOP

SOURCES = {
    "openwrt": ("16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451",
                "6364bfa0daae5aa4a52eee52409e0cd24e414082c0e754dd369359e915516128"),
    "packages": ("6119c60dadf3b27ce66916cfaf855875ad93561c",
                 "9826131ab194bff70d857c99035827a3cb63609570d339564103bef823c3ccc2"),
    "luci": ("140badcef72924e8bfa895c74525d79575462520",
             "4003806675bba9df3b7f2a1f3ce68c31fff001e5b67a3ad47fd9a9a59d35f4b9"),
}
TREE = WORK / "openwrt"


def fetch(name, revision, digest):
    pins = WORK / "pins"
    pins.mkdir(parents=True, exist_ok=True)
    path = pins / (name + ".tar.gz")
    dest = WORK / name
    stamp = WORK / (name + ".revision")
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        tmp = Path(folder)
        if not path.exists():
            subprocess.run(["curl", "-fLSs", "--proto", "=https", "--retry", "3",
                            "--connect-timeout", "15", "--max-time", "600",
                            "-o", tmp / "download",
                            f"https://codeload.github.com/openwrt/{name}/tar.gz/{revision}"],
                           check=True)
            check(tmp / "download", digest)
            (tmp / "download").replace(path)
        check(path, digest)
        if dest.exists():
            if dest.is_symlink() or not stamp.is_file() or stamp.read_text().strip() != digest:
                raise RuntimeError(f"Unknown source tree: {dest}. Move it aside and retry.")
            return
        with tarfile.open(path, "r:gz") as archive:
            archive.extractall(tmp, filter="data")
        (tmp / f"{name}-{revision}").rename(dest)
        stamp.write_text(digest + "\n")


def prepare():
    if os.environ.get("RG_FULL_PROFILE") or os.environ.get("RG_MODEL_BASE", "0") != "0":
        raise RuntimeError("unsupported legacy build profile")
    if any(c.isspace() for c in str(TOP)):
        raise RuntimeError("OpenWrt needs a build path without spaces")
    for name, pair in SOURCES.items():
        fetch(name, *pair)
    feeds = "".join(f"src-link {name} {WORK/name}\n" for name in ("packages", "luci"))
    (TREE / "feeds.conf").write_text(feeds)
    subprocess.run(["bash", HERE/"board.sh"], check=True)
    for args in (("update", "-a"), ("install", "-a", "-p", "luci"), ("install", "cgi-io")):
        subprocess.run(["./scripts/feeds", *args], cwd=TREE, check=True)
    subprocess.run(["make", "-j1", "defconfig"], cwd=TREE, check=True)
    config = (TREE / ".config").read_text().splitlines()
    for setting in ('CONFIG_TARGET_PROFILE="DEVICE_quectel_rg500l-eu"',
                    'CONFIG_TARGET_ARCH_PACKAGES="aarch64_cortex-a53"',
                    'CONFIG_TARGET_ROOTFS_INITRAMFS=y', 'CONFIG_PACKAGE_luci-ssl=y',
                    'CONFIG_PACKAGE_luci-i18n-base-zh-cn=y', 'CONFIG_PACKAGE_firewall4=y'):
        if setting not in config:
            raise RuntimeError("missing device setting: " + setting)
    print("PASS: locked MT6890 OpenWrt profile and feeds")


if __name__ == "__main__":
    prepare()
