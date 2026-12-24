#!/usr/bin/env bash
# Build the QEMU NAND kernel from the prepared native tree, preserving other caches.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$PWD/work/firmware
tree=$work/openwrt
native=$tree/build_dir/target-aarch64_cortex-a53_musl/linux-mediatek_mt6890/linux-6.18.67
sim=$(realpath -m "${1:-$work/sim/ab256}")
[[ $sim == "$work/"* && -s "$native/.config.set" ]] || { echo "Need native build and a work/firmware output" >&2; exit 1; }
[[ ! -e $sim ]] || { echo "Choose a new simulator output: $sim" >&2; exit 1; }
mkdir -p "$(dirname "$sim")"
tmp=$(mktemp -d "$(dirname "$sim")/prepare.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cp -a --reflink=auto "$native/." "$tmp/"
export ARCH=arm64 STAGING_DIR="$tree/staging_dir"
toolchains=("$STAGING_DIR"/toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc)
[[ ${#toolchains[@]} = 1 && -x ${toolchains[0]} ]]
export CROSS_COMPILE="${toolchains[0]%gcc}" PATH="$STAGING_DIR/host/bin:$PATH"
cp "$native/.config.set" "$tmp/.config"
# Keep module ABI, reset only the built-in management initramfs.
"$tmp/scripts/config" --file "$tmp/.config" -m MTD_NAND_NANDSIM -e MTD_NAND_ECC_SW_BCH \
    -e BCH -e MTD_NAND_ECC_SW_HAMMING -e DEVTMPFS -e BLK_DEV_INITRD -e RD_GZIP -e VIRTIO_BLK \
    -e MTD_UBI -e MTD_UBI_BLOCK -e UBIFS_FS -e OVERLAY_FS -e TMPFS -e TMPFS_XATTR \
    --set-str INITRAMFS_SOURCE ""
make -C "$tmp" olddefconfig
make -C "$tmp" -j"${FW_JOBS:-8}" Image modules
test -s "$tmp/arch/arm64/boot/Image" && test -s "$tmp/drivers/mtd/nand/raw/nandsim.ko"
mv -- "$tmp" "$sim"
trap - EXIT
