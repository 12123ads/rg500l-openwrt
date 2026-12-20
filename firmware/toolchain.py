"""Cross compiler taken from the generated OpenWrt staging tree."""
import os

from . import tree


def cross():
    staging = tree.TREE / "staging_dir"
    (cc,) = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(os.environ, STAGING_DIR=str(staging), ARCH="arm64", CROSS_COMPILE=str(cc)[:-3],
               LC_ALL="C", PATH=str(staging / "host/bin") + ":" + os.environ["PATH"],
               KBUILD_BUILD_USER="rg500l", KBUILD_BUILD_HOST="ubi-test", KBUILD_BUILD_VERSION="1",
               KBUILD_BUILD_TIMESTAMP="2026-12-14 00:00:00 UTC")
    return cc, env
