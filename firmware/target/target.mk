# SPDX-License-Identifier: GPL-2.0-only
ARCH:=aarch64
SUBTARGET:=mt6890
BOARDNAME:=MT6890 / RG500L-EU (AB256)
CPU_TYPE:=cortex-a53
FEATURES:=fpu gpio nand pci pcie squashfs usb usbgadget
KERNELNAME:=Image
DEFAULT_PROFILE:=quectel_rg500l-eu
# The other MediaTek boards patch a different Ethernet and NAND interface.
ifeq ($(CURDIR),$(PLATFORM_DIR))
PATCH_DIR:=$(PLATFORM_DIR)/mt6890/patches-6.18
FILES_DIR:=$(PLATFORM_DIR)/mt6890/files
endif
