# Use checkout sources and the normal OpenWrt recipe patches, also in the SDK.
RG_SOURCE_ROOT ?= $(TOPDIR)/sources
RG_PACKAGE_SOURCE := $(RG_SOURCE_ROOT)/$(patsubst libjson-c,json-c,$(notdir $(CURDIR)))
ifneq ($(wildcard $(RG_PACKAGE_SOURCE)/.),)
  PKG_SKIP_DOWNLOAD := 1
  define Build/Prepare
	$(CP) $(RG_PACKAGE_SOURCE)/. $(PKG_BUILD_DIR)/
	$(Build/Patch)
  endef
endif
