# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk
PKG_NAME:=rg500l-modem
PKG_RELEASE:=14
PKG_VERSION:=1.0
PKG_LICENSE:=GPL-2.0-only
include $(INCLUDE_DIR)/package.mk

define Package/rg500l-modem
  SECTION:=net
  CATEGORY:=Network
  TITLE:=RG500L-EU internal cellular WAN
  DEPENDS:=@TARGET_mediatek_mt6890 +netifd +jsonfilter +jshn +ip-full +rpcd +libubus +libubox \
	+ucode +ucode-mod-fs +ucode-mod-uci +ucode-mod-ubus +@BUSYBOX_CONFIG_FSYNC +@BUSYBOX_CONFIG_FLOCK +@BUSYBOX_CONFIG_SHA256SUM \
	+@BUSYBOX_CONFIG_FEATURE_MD5_SHA1_SUM_CHECK +@BUSYBOX_CONFIG_UNAME \
	+@BUSYBOX_CONFIG_DD +@BUSYBOX_CONFIG_TIMEOUT +@BUSYBOX_CONFIG_CHROOT
  EXTRA_DEPENDS:=libuci20250120 (>=2026.03.12~74f6277a-r2)
endef

define Package/rg500l-modem/conffiles
/etc/config/rg500l
/etc/config/rg_cell_schedule
endef

define Build/Prepare
	$(INSTALL_DIR) $(PKG_BUILD_DIR)
	$(CP) ./ril.c ./telemetry.h ./notices.c $(PKG_BUILD_DIR)/
endef

define Build/Compile
	$(TARGET_CC) $(TARGET_CPPFLAGS) $(TARGET_CFLAGS) -std=gnu11 \
		-o $(PKG_BUILD_DIR)/ril $(PKG_BUILD_DIR)/ril.c $(TARGET_LDFLAGS) -ldl
	$(TARGET_CC) $(TARGET_CPPFLAGS) $(TARGET_CFLAGS) -std=gnu11 \
		-o $(PKG_BUILD_DIR)/notices $(PKG_BUILD_DIR)/notices.c $(TARGET_LDFLAGS) -lubus -lubox
endef

define Package/rg500l-modem/install
	$(INSTALL_DIR) $(1)
	$(CP) ./files/* $(1)/
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/ril $(1)/usr/libexec/rg500l/ril
	chmod 0700 $(1)/usr/libexec/rg500l/ril
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/notices $(1)/usr/libexec/rg500l/notices
	chmod 0700 $(1)/usr/libexec/rg500l/notices
endef
$(eval $(call BuildPackage,rg500l-modem))
