#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=6.12.112
dl="${LINUX_TARBALL:-$HOME/orca/projects/500L/build/openwrt-port/openwrt/dl/linux-$version.tar.xz}"
export STAGING_DIR="$PWD/work/sdk/staging_dir"
export CROSS_COMPILE="${CROSS_COMPILE:-$(echo "$STAGING_DIR"/toolchain-*/bin)/aarch64-openwrt-linux-}"
export ARCH=arm64
export PATH="$PATH:$STAGING_DIR/host/bin"
echo "164dc9d1f6c93c61a15e1f071c48379b467f2b17c469cce7223471968208ed03  $dl" | sha256sum -c -
cd work/uboot
[ -f linux-$version/Makefile ] || tar -xf "$dl"
cd linux-$version
# Give the simulated NAND master a name usable with mtdparts=.
ns=drivers/mtd/nand/raw/nandsim.c
if ! grep -q '"rgtest"' "$ns"; then
    sed -i '/ret = mtd_device_register(nsmtd/i\        nsmtd->name = "rgtest";' "$ns"
fi
if ! grep -q "chip->options |= NAND_NO_SUBPAGE_WRITE" "$ns"; then
    sed -i '/chip->options[[:space:]]*|= NAND_SKIP_BBTSCAN/i\        chip->options |= NAND_NO_SUBPAGE_WRITE;' "$ns"
fi
make tinyconfig
scripts/config -e 64BIT -e PRINTK -e BUG -e ARM64_4K_PAGES -e BLK_DEV_INITRD -e RD_GZIP -e BINFMT_ELF -e BINFMT_SCRIPT \
 -e TTY -e SERIAL_AMBA_PL011 -e SERIAL_AMBA_PL011_CONSOLE -e ARM_AMBA -e DEVTMPFS -e DEVTMPFS_MOUNT -e PROC_FS -e SYSFS -e SHMEM -e PRINTK_TIME -e TMPFS -e FUTEX -e FILE_LOCKING -e MULTIUSER -e POSIX_TIMERS -e SYSCTL -e SYSFS_SYSCALL \
 -e MTD -e MTD_RAW_NAND -e MTD_NAND_NANDSIM -e MTD_CMDLINE_PARTS -e MTD_UBI -e MTD_UBI_BLOCK -e MISC_FILESYSTEMS -e SQUASHFS -e SQUASHFS_XZ -e NET -e UNIX -e INET -e NETDEVICES -e ETHERNET -e VIRTIO_MENU -e VIRTIO_MMIO -e VIRTIO_NET -e BLOCK -e BLK_DEV -e VIRTIO_BLK -e ARM_PSCI_FW -e ARM_GIC -e ARM_GIC_V3 -e ARCH_VIRT -e KERNEL_GZIP -e CRC32 -e KALLSYMS -e BINFMT_MISC -e IKCONFIG -e IKCONFIG_PROC -e EPOLL -e SIGNALFD -e TIMERFD -e EVENTFD -e FHANDLE -e ADVISE_SYSCALLS -e RELOCATABLE -d RANDOMIZE_BASE
make olddefconfig
make -j"${JOBS:-14}" Image
