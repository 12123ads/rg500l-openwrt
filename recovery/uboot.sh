#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export STAGING_DIR="$PWD/work/sdk/staging_dir"
export CROSS_COMPILE="${CROSS_COMPILE:-$(echo "$STAGING_DIR"/toolchain-*/bin)/aarch64-openwrt-linux-}"
v=2025.10
file=u-boot-$v.tar.bz2
archive="${UBOOT_TARBALL:-$HOME/orca/projects/500L/build/openwrt-port/openwrt/dl/$file}"
src="$PWD/work/uboot/u-boot-$v"
out="$PWD/work/uboot/rg"
echo "b4f032848e56cc8f213ad59f9132c084dbbb632bc29176d024e58220e0efdf4a  $archive" | sha256sum -c -
mkdir -p work/uboot
[ -f "$src/Makefile" ] || tar -xf "$archive" -C work/uboot
target="$src/board/quectel/rg500l"
mkdir -p "$target"
cp recovery/board/{rg500l.c,Makefile,Kconfig} "$target/"
cp recovery/board/rg500l.h "$src/include/configs/"
cp recovery/board/rg500l_defconfig "$src/configs/"
cp openwrt/target/linux/gem6xxx/dts/mt6890-rg500l-current.dts "$src/arch/arm/dts/"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1797120000}"
tar -xOf "$archive" "u-boot-$v/arch/arm/Kconfig" | sed -e '/^config ARCH_QEMU$/e cat recovery/board/target' -e '/^source "arch\/arm\/mach-qemu\/Kconfig"/a source "board/quectel/rg500l/Kconfig"' > "$src/arch/arm/Kconfig"
grep -q quectel "$src/arch/arm/Kconfig"
make -C "$src" O="$out" rg500l_defconfig
make -C "$src" O="$out" -j"${JOBS:-12}" u-boot.bin
