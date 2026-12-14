# Invoke the LG6851F package rules with the 23.05.3 userspace toolchain.
# Do not build the parent target's 6.18 kernel or its generic rootfs.
export TOPDIR := $(CURDIR)
export OPENWRT_BUILD := 1
export LC_ALL := C
export SOURCE_DATE_EPOCH := 1711152000
export PATH := $(TOPDIR)/staging_dir/host/bin:$(PATH)
export STAGING_DIR := $(TOPDIR)/staging_dir/target-aarch64_cortex-a53_musl
include .config
ifneq ($(CONFIG_TARGET_mediatek_mt6890_DEVICE_quectel_rg500l-eu)$(CONFIG_USE_APK)$(CONFIG_GCC_VERSION),y"12.3.0")
  $(error Expected RG500L-EU, opkg and the GCC 12.3.0 SDK)
endif

packages := libs/toolchain libs/libnl-tiny libs/libjson-c utils/lua libs/libubox \
            system/uci system/ubus system/ubox rg500l/platform
.PHONY: rg500l-packages $(packages)
rg500l-packages: $(packages)
libs/libnl-tiny libs/libjson-c utils/lua: libs/toolchain
libs/libubox: libs/libjson-c utils/lua
system/uci system/ubus: libs/libubox
system/ubox: system/uci system/ubus libs/libnl-tiny
rg500l/platform: system/ubox
$(packages):
	@mkdir -p $(STAGING_DIR)/stamp $(STAGING_DIR)/pkginfo tmp/stamp
	+$(MAKE) -r -C package/$@ compile
