# SPDX-License-Identifier: GPL-2.0-only
ARCH:=aarch64
SUBTARGET:=mt6890
BOARDNAME:=MT6890 / RG500L-EU (AB256)
# Match the 23.05.3 userspace ABI on the A55 cores.
CPU_TYPE:=cortex-a53
FEATURES:=fpu gpio nand squashfs usb usbgadget
DEFAULT_PACKAGES += rg500l-platform uci ubus ubox logd getrandom jshn
