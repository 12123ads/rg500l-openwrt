# SPDX-License-Identifier: GPL-2.0-only
ARCH:=aarch64
SUBTARGET:=mt6890
BOARDNAME:=MT6890 / RG500L-EU (AB256)
# Match the AArch64 userspace ABI on the A55 cores.
CPU_TYPE:=cortex-a53
FEATURES:=fpu gpio nand squashfs usb usbgadget
DEFAULT_PACKAGES += base-files busybox procd ubus uci netifd firewall4 apk-mbedtls
