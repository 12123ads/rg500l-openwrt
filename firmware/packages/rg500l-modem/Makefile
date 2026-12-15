# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk
PKG_NAME:=rg500l-modem
PKG_RELEASE:=1
PKG_VERSION:=1.0
PKG_LICENSE:=GPL-2.0-only
include $(INCLUDE_DIR)/package.mk

define Package/rg500l-modem
  SECTION:=net
  CATEGORY:=Network
  TITLE:=RG500L-EU internal cellular WAN
  DEPENDS:=@TARGET_mediatek_mt6890 +netifd +jsonfilter +jshn +ip-full +rpcd
  PKGARCH:=all
endef

define Build/Compile
endef

define Package/rg500l-modem/install
	$(CP) ./files/* $(1)/
endef
$(eval $(call BuildPackage,rg500l-modem))
