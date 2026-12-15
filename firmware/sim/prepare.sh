#!/usr/bin/env bash
# Prepare a QEMU-only NAND kernel without altering the firmware build.
set -euo pipefail
cd "$(dirname "$0")/../.."
export ARCH=arm64
tree="$PWD/work/firmware/openwrt"
export STAGING_DIR="$tree/staging_dir"
export PATH="$STAGING_DIR/host/bin:$PATH"
export CROSS_COMPILE="$(echo "$STAGING_DIR"/toolchain-aarch64_*/bin)/aarch64-openwrt-linux-"
work="$PWD/work/firmware"
tree="$work/openwrt"
mt="$tree/target/linux/mediatek/mt6890"
base="$tree/target/linux/generic"
native="$tree/build_dir/target-aarch64_cortex-a53_musl/linux-mediatek_mt6890/linux-6.18.67"
sim="$work/sim/linux"
[ -s "$native/.config.set" ] || { echo 'Build the native firmware kernel first' >&2; exit 1; }
mkdir -p "$work/sim"
tmp=$(mktemp -d "$work/sim/prepare.XXXXXXXX")
trap 'rm -r -- "$tmp"' EXIT
tar -xf "$tree/dl/linux-6.18.67.tar.xz" -C "$tmp" --strip-components=1
for src in "$base/files" "$base/files-6.18" "$mt/files"; do
	if [ -d "$src" ]; then cp -a "$src/." "$tmp/"; fi
done
export LC_ALL=C
for dir in "$base"/{backport,pending,hack}-6.18 "$mt/patches-6.18"; do
	"$tree/scripts/patch-kernel.sh" "$tmp" "$dir"
done
bash "$mt/prepare-network.sh" "$tree/dl/linux-6.18.67.tar.xz" "$tmp"
cp "$native/.config.set" "$tmp/.config"
"$tmp/scripts/config" --file "$tmp/.config" -e MTD_NAND_NANDSIM -e MTD_NAND_ECC_SW_BCH \
	-e MTD_NAND_ECC_SW_HAMMING -e DEVTMPFS -e BLK_DEV_INITRD -e RD_GZIP \
	-e MTD_UBI -e UBIFS_FS -e OVERLAY_FS -e TMPFS -e TMPFS_XATTR
if [ -d "$sim" ]; then
	mv "$sim" "$work/sim/previous.$(date +%s)"
fi
mv "$tmp" "$sim"
trap - EXIT
make -C "$sim" olddefconfig
make -C "$sim" -j"${JOBS:-8}" Image
