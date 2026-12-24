# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk
PKG_NAME:=luci-app-rg500l
PKG_RELEASE:=14
PKG_VERSION:=1.0
PKG_LICENSE:=GPL-2.0-only
include $(INCLUDE_DIR)/package.mk

define Package/luci-app-rg500l
  SECTION:=luci
  CATEGORY:=LuCI
  TITLE:=RG500L-EU cellular management
  DEPENDS:=+rg500l-modem +luci-base +luci-mod-network
  PKGARCH:=all
endef

define Build/Compile
endef

define Package/luci-app-rg500l/install
	$(CP) ./files/* $(1)/
endef
$(eval $(call BuildPackage,luci-app-rg500l))
