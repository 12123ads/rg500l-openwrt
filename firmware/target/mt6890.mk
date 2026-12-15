# SPDX-License-Identifier: GPL-2.0-only
# Export raw Images to the host-side LK packer. Never use the generic FIT
# or concatenated kernel/rootfs recipe on this device.
define Device/quectel_rg500l-eu
  DEVICE_VENDOR := Quectel
  DEVICE_MODEL := RG500L-EU
  DEVICE_VARIANT := MT6890 AB256
  DEVICE_DTS_DIR := $(TOPDIR)/target/linux/mediatek/mt6890/dts
  DEVICE_DTS := rg500l
  SUPPORTED_DEVICES := cyber,rg500l-eu-aa
  KERNEL_LOADADDR := 0x40080000
  KERNEL := kernel-bin
  KERNEL_INSTALL := 1
  KERNEL_INITRAMFS := kernel-bin
  BLOCKSIZE := 256k
  PAGESIZE := 4096
  FILESYSTEMS := squashfs
  IMAGES :=
endef
TARGET_DEVICES += quectel_rg500l-eu
