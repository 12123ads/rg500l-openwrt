# Source from the repository root.
export ARCH=arm64
out="$PWD/work/rgkernel"
linux="$out/linux-6.18.67"
export STAGING_DIR="$out/sdk/staging_dir"
export CROSS_COMPILE="$(echo "$STAGING_DIR"/toolchain-*/bin)/aarch64-openwrt-linux-"
export KBUILD_BUILD_USER=rg500l KBUILD_BUILD_HOST=openwrt KBUILD_BUILD_TIMESTAMP='2026-12-14 00:00:00 UTC'
export KBUILD_BUILD_VERSION=1
export PATH="$STAGING_DIR/host/bin:$PATH"
