# SPDX-License-Identifier: GPL-2.0-only
define Device/quectel_rg500l-eu
  DEVICE_VENDOR := Quectel
  DEVICE_MODEL := RG500L-EU
  DEVICE_DTS_DIR := $(TOPDIR)/target/linux/mediatek/mt6890/dts
  DEVICE_DTS := mt6890-rg500l-phy13
  SUPPORTED_DEVICES := cyber,rg500l-eu-aa
  BLOCKSIZE := 256k
  PAGESIZE := 4096
  IMAGE_SIZE := 262144k
  DEVICE_PACKAGES := base-files busybox procd netifd firewall4
  FILESYSTEMS := squashfs
  # AB256 requires signed MT6890 boot and rootfs_sig, never a generic FIT.
  IMAGES :=
endef
TARGET_DEVICES += quectel_rg500l-eu
