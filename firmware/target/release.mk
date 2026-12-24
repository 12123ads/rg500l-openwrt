# SPDX-License-Identifier: GPL-2.0-only
# Loaded alongside the MediaTek Makefile with LINUX_DIR set to a private copy.
export PATH := $(STAGING_DIR_HOST)/bin:$(TARGET_PATH)

.PHONY: rg-slot-kernel
rg-slot-kernel:
	+$(KERNEL_MAKE) olddefconfig
	+$(KERNEL_MAKE) $(KERNEL_MAKEOPTS_IMAGE) Image
