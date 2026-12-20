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
case "${1:-nand}" in
    nand) sim="$work/sim/linux";;
    board) sim="$work/sim/board";;
    med) sim="$work/sim/med";;
    flows) sim="$work/sim/flows";;
    cycle) sim="$work/sim/cycle";;
    *) echo "usage: prepare.sh [nand|board|cycle|flows|med]" >&2; exit 2;;
esac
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
if [[ ${1:-nand} == med ]]; then
    # Resolve the whole MED branch with the real CCCI sources. No mock
    # headers, MMIO transport, signing, module installation or boot target.
    if grep -q 'mt6890_ppe_xmit' "$tmp/net/netfilter/nf_flow_table_ip.c"; then
        echo 'Prepare a plain firmware tree before firmware-sim-med' >&2
        exit 1
    fi
    cmp kernel/src/drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c \
        "$tmp/drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c"
    for header in kernel/src/include/linux/rg500l_med*.h; do
        cmp "$header" "$tmp/include/linux/${header##*/}"
    done
    echo 'subdir-ccflags-y += -DCONFIG_MTK_TINYSYS_MEDMCU_SUPPORT' >>"$tmp/drivers/misc/mediatek/Makefile"
elif [[ ${1:-nand} == flows ]]; then
    # Only use an ordinary base tree. The test module adds the nft hooks
    # after the isolated kernel is built, never the physical Ethernet DMA.
    if grep -q 'mt6890_ppe_xmit' "$tmp/net/netfilter/nf_flow_table_ip.c"; then
        echo 'Prepare a plain firmware tree before firmware-sim-flows' >&2
        exit 1
    fi
    patch --batch --fuzz=0 -p1 -d "$tmp" <firmware/target/mt6890-account.diff
    cp kernel/src/include/linux/mt6890_ppe.h "$tmp/include/linux/"
fi
cp "$native/.config.set" "$tmp/.config"
"$tmp/scripts/config" --file "$tmp/.config" -e MTD_NAND_NANDSIM -e MTD_NAND_ECC_SW_BCH \
	-e MTD_NAND_ECC_SW_HAMMING -e DEVTMPFS -e BLK_DEV_INITRD -e RD_GZIP \
	-e MTD_UBI -e UBIFS_FS -e OVERLAY_FS -e TMPFS -e TMPFS_XATTR
if [[ ${1:-nand} != nand ]]; then
    "$tmp/scripts/config" --file "$tmp/.config" -e SPMI -e GPIO_SIM -e PACKET \
        -e RTC_CLASS -e RTC_INTF_SYSFS -e RTC_DRV_PL031 -d RTC_HCTOSYS -d RTC_SYSTOHC \
        -e USB -e USB_GADGET -e USB_CONFIGFS -e USB_CONFIGFS_F_FS -e USB_CONFIGFS_ECM \
        -e USB_DUMMY_HCD -e USB_NET_DRIVERS -e USB_USBNET -e USB_NET_CDCETHER
fi
if [[ ${1:-nand} == cycle ]]; then
    "$tmp/scripts/config" --file "$tmp/.config" -m MTD_NAND_NANDSIM
fi
if [ -d "$sim" ]; then
	mv "$sim" "$work/sim/previous.$(date +%s)"
fi
mv "$tmp" "$sim"
trap - EXIT
make -C "$sim" olddefconfig
make -C "$sim" -j"${JOBS:-8}" Image
if [[ ${1:-nand} != nand ]]; then
    for opt in SPMI GPIO_SIM PACKET RTC_INTF_SYSFS RTC_DRV_PL031 USB_DUMMY_HCD \
               USB_NET_CDCETHER USB_CONFIGFS_ECM USB_CONFIGFS_F_FS; do
        grep -qx "CONFIG_$opt=y" "$sim/.config" || { echo "missing $opt" >&2; exit 1; }
    done
    grep -qx '# CONFIG_RTC_HCTOSYS is not set' "$sim/.config"
    grep -qx '# CONFIG_RTC_SYSTOHC is not set' "$sim/.config"
    make -C "$sim" -j"${JOBS:-8}" modules
    test -s "$sim/Module.symvers"
    if [[ $1 == cycle ]]; then
        grep -qx 'CONFIG_MTD_NAND_NANDSIM=m' "$sim/.config"
        test -s "$sim/drivers/mtd/nand/raw/nandsim.ko"
    fi
    if [[ $1 == med ]]; then
        for sym in rg_med_irq rg_med_watchdog rg_med_register_owner rg_med_register_mbox rg_med_firmware_ready rg_med_box_interrupt dpmaif_ipi_rx_request; do
            grep -Eq " [tT] $sym$" "$sim/System.map" || { echo "missing $sym" >&2; exit 1; }
        done
        grep -aq "MED stop unconfirmed" "$sim/arch/arm64/boot/Image"
    fi
    echo "PASS isolated $1 kernel $sim"
fi
