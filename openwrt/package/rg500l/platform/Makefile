include $(TOPDIR)/rules.mk

PKG_NAME:=rg500l-platform
PKG_RELEASE:=1
PKGARCH:=all

include $(INCLUDE_DIR)/package.mk

define Package/rg500l-platform
  SECTION:=base
  CATEGORY:=Base system
  TITLE:=RG500L-EU board configuration and runtime scripts
  DEPENDS:=+uci +ubus +jshn
endef

define Build/Compile
endef

define Package/rg500l-platform/install
	$(CP) ./files/. $(1)/
endef

$(eval $(call BuildPackage,rg500l-platform))
