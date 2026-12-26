"""Fetch an immutable OpenWrt checkout and local feed trees, separate from device data."""
import os
import shutil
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
ARGON = ("ffddd4c3c27c55031881c7e7906f649206c4ee04",
         "d39c7dbdcedbeb4a53fff6a7436f5f86564b5162705a5a1b69477e1405968250")
NIKKI = ("2f47af550bc2562f103b4966f494e456b0e0b931",
         "cb80ef67a8a1edeb38bf9b087cf8d0317ca2fa0f0ee6b85b6e07c614fe063ca1")
TREE = WORK / "openwrt"


def fetch(name, revision, digest, owner="openwrt"):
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
                            f"https://codeload.github.com/{owner}/{name}/tar.gz/{revision}"],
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


def board_package(source, feed="packages"):
    """Stage the board's native package variants without changing the pinned feed."""
    board = WORK / "board-packages" / source.name
    entry = TREE / "package/feeds" / feed / source.name
    if not entry.is_symlink() or entry.resolve() not in (source, board):
        raise RuntimeError("unexpected feed package path: " + source.name)
    if board.exists():
        shutil.rmtree(board)
    shutil.copytree(source, board, symlinks=True)
    if entry.resolve() != board:
        entry.unlink()
        entry.symlink_to(board)
    return board


def stage_lan_speed():
    source = WORK / "packages/net/librespeed-go"
    board = board_package(source)
    recipe = (source / "Makefile").read_text()
    if "PKG_RELEASE:=5\n" not in recipe or "include ../../lang/golang/golang-package.mk" not in recipe:
        raise RuntimeError("unexpected native librespeed-go recipe")
    (board / "Makefile").write_text(recipe.replace("PKG_RELEASE:=5\n", "PKG_RELEASE:=7\n")
                                    .replace("include ../../lang/golang/", "include $(TOPDIR)/feeds/packages/lang/golang/"))
    (board / "patches").mkdir(exist_ok=True)
    shutil.copyfile(HERE / "target/librespeed-lan-abort.patch", board / "patches/980-rg500l-abort.patch")
    shutil.copyfile(HERE / "files/etc/config/librespeed-go", board / "files/librespeed-go.config")


def stage_terminal():
    board = board_package(WORK / "packages/utils/ttyd")
    subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0", "-i", HERE / "target/ttyd-native.patch"],
                   cwd=board, check=True)
    shutil.copyfile(HERE / "files/etc/config/ttyd", board / "files/ttyd.config")
    shutil.copyfile(HERE / "target/ttyd-tls.sh", board / "files/rg-ttyd-tls")


def stage_themes():
    # Remove the retired recipe from previously prepared OpenWrt trees.
    glass = TREE / "package/luci-theme-glass"
    if glass.is_dir():
        shutil.rmtree(glass)
    name = "luci-theme-argon"
    fetch(name, *ARGON, owner="jerrykuku")
    source = WORK / name
    dest = TREE / "package" / name
    dest.mkdir(exist_ok=True)
    for file in ("Makefile", "LICENSE"):
        shutil.copyfile(source / file, dest / file)
    for directory in ("htdocs", "less", "po", "root", "ucode"):
        if (source / directory).is_dir():
            shutil.copytree(source / directory, dest / directory, dirs_exist_ok=True)
    bootstrap = board_package(WORK / "luci/themes/luci-theme-bootstrap", "luci")
    for theme in (bootstrap, TREE / "package/luci-theme-argon"):
        subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0",
                        "-i", HERE / "target" / (theme.name + "-home.patch")],
                       cwd=theme, check=True)


def prepare():
    if os.environ.get("RG_FULL_PROFILE") or os.environ.get("RG_MODEL_BASE", "0") != "0":
        raise RuntimeError("unsupported legacy build profile")
    if any(c.isspace() for c in str(TOP)):
        raise RuntimeError("OpenWrt needs a build path without spaces")
    for name, pair in SOURCES.items():
        fetch(name, *pair)
    fetch("OpenWrt-nikki", *NIKKI, owner="nikkinikki-org")
    feeds = "".join(f"src-link {name} {WORK/name}\n" for name in ("packages", "luci"))
    (TREE / "feeds.conf").write_text(feeds + f"src-link nikki {WORK/'OpenWrt-nikki'}\n")
    subprocess.run(["bash", HERE/"board.sh"], check=True)
    for args in (("update", "-a"), ("install", "-a", "-p", "luci"),
                 ("install", "cgi-io", "librespeed-cli", "librespeed-go", "netbird", "ttyd", "wget", "coreutils", "curl", "yq"),
                 ("install", "-p", "nikki", "mihomo-meta", "nikki", "luci-app-nikki")):
        subprocess.run(["./scripts/feeds", *args], cwd=TREE, check=True)
    # feeds installs both providers of mihomo; their upstream conflicts are reciprocal.
    if (TREE / "package/feeds/nikki/mihomo-alpha").is_symlink():
        subprocess.run(["./scripts/feeds", "uninstall", "mihomo-alpha"], cwd=TREE, check=True)
    stage_lan_speed()
    stage_terminal()
    stage_themes()
    config_path = TREE / ".config"
    # Supply newly available packages to existing build trees, preserving explicit choices.
    selections = config_path.read_text().splitlines()
    board_config = (HERE / "config").read_text().splitlines()
    for package in ("netbird", "mihomo-meta", "nikki", "luci-app-nikki", "luci-i18n-nikki-zh-cn"):
        key = "CONFIG_PACKAGE_" + package
        if not any(line.startswith(key + "=") or line == f"# {key} is not set" for line in selections):
            selections.append(next(line for line in board_config if line.startswith(key + "=")))
    if "CONFIG_PACKAGE_luci-theme-argon=m" in selections:
        selections[selections.index("CONFIG_PACKAGE_luci-theme-argon=m")] = "CONFIG_PACKAGE_luci-theme-argon=y"
    config_path.write_text("\n".join(selections) + "\n")
    subprocess.run(["make", "-j1", "defconfig"], cwd=TREE, check=True)
    config = config_path.read_text().splitlines()
    for setting in ('CONFIG_TARGET_PROFILE="DEVICE_quectel_rg500l-eu"',
                    'CONFIG_TARGET_ARCH_PACKAGES="aarch64_cortex-a53"',
                    'CONFIG_TARGET_ROOTFS_INITRAMFS=y', 'CONFIG_PACKAGE_luci-ssl=y',
                    'CONFIG_PACKAGE_luci-i18n-base-zh-cn=y', 'CONFIG_PACKAGE_firewall4=y'):
        if setting not in config:
            raise RuntimeError("missing device setting: " + setting)
    print("PASS: locked MT6890 OpenWrt profile and feeds")


if __name__ == "__main__":
    prepare()
