"""The reusable OpenWrt tree contains no model credentials or modem files."""
import os

from kernel.mtk import require
from firmware import TOP, WORK, fullimage, upgrade
from . import build, install


def prepare():
    build.guard()
    tree = WORK / "openwrt"
    luci = WORK / "luci"
    install.isolated(tree, luci)
    require(os.environ.get("RG_MODEL_BASE") == "1" and
            os.environ.get("RG_FULL_PROFILE") == "aonly" and
            (TOP.parent / "model-cache").is_file(), "not a model build directory")
    require(not any(upgrade.directory(tree / "files").iterdir()), "nonempty base overlay")
    for path, data in install.patched(luci, "luci.patch", install.LUCI_HASHES).items():
        if (luci / path).read_bytes() != data:
            install.put(luci / path, data)
    procd = (install.FULL / "procd-failure.patch").read_bytes()
    if not (tree / install.PATCH).exists() or (tree / install.PATCH).read_bytes() != procd:
        install.put(tree / install.PATCH, procd)
    # Password-only server. Keep host-key generation and the SSH client intact.
    recipe = tree / "package/network/services/dropbear/Makefile"
    data = upgrade.read(recipe, 1 << 20)
    anchor = b"\tDO_MOTD,0 \\\n"
    option = b"\tDROPBEAR_SVR_PUBKEY_AUTH,0 \\\n"
    original = data.replace(anchor + option, anchor)
    require(fullimage.sha(original) ==
            "c9f23ff7e75e7c9765b23c51948f15e609bf5c9cb2c280e4d4e47ffde2a5fa5e"
            and original.count(anchor) == 1, "unexpected Dropbear recipe")
    if data == original:
        install.put(recipe, original.replace(anchor, anchor + option))
    install.configure(tree / ".config")


if __name__ == "__main__":
    prepare()
