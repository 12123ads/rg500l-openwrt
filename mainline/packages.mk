export MAKE_JOBSERVER=$(filter --jobserver%,$(MAKEFLAGS))
export TOPDIR := $(CURDIR)
export OPENWRT_BUILD := 1
export LC_ALL := C
export PATH := $(TOPDIR)/staging_dir/host/bin:$(PATH)
export STAGING_DIR := $(TOPDIR)/staging_dir/target-aarch64_cortex-a53_musl
include .config
all: libs/libusb libs/openssl libs/libmd
libs/libusb libs/openssl libs/libmd: libs/toolchain
.PHONY: all libs/toolchain libs/libusb libs/openssl libs/libmd
libs/toolchain libs/libusb libs/openssl libs/libmd:
	@mkdir -p $(STAGING_DIR)/stamp $(STAGING_DIR)/pkginfo tmp/stamp
	+$(MAKE) -r -C package/$@ compile
