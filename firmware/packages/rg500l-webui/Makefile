# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk

PKG_NAME:=rg500l-webui
PKG_VERSION:=1.0
PKG_RELEASE:=22
PKG_LICENSE:=GPL-2.0-only MIT BSD-2-Clause
PKG_FILE_DEPENDS:=$(CURDIR)/frontend/src $(wildcard $(CURDIR)/frontend/public $(CURDIR)/frontend/scripts $(CURDIR)/frontend/*.json $(CURDIR)/frontend/*.ts $(CURDIR)/frontend/*.html)

include $(INCLUDE_DIR)/package.mk

define Package/rg500l-webui
  SECTION:=net
  CATEGORY:=Network
  TITLE:=RG500L standalone management homepage
  DEPENDS:=@TARGET_mediatek_mt6890 +luci-app-rg500l +rg500l-modem +uhttpd-mod-ubus +rpcd-mod-ucode +@BUSYBOX_CONFIG_FSYNC +@BUSYBOX_CONFIG_SHA256SUM
  EXTRA_DEPENDS:=rg500l-modem (>=1.0-r13), libuci20250120 (>=2026.03.12~74f6277a-r2)
  DEFAULT:=y if TARGET_mediatek_mt6890
  PKGARCH:=all
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	tar -C ./frontend --exclude=node_modules --exclude=dist --exclude=htdocs --exclude=.git -cf - . | tar -C $(PKG_BUILD_DIR) -xf -
endef

define Build/Compile
	cd $(PKG_BUILD_DIR) && export npm_config_cache="$(DL_DIR)/rg500l-webui-npm" && \
		npm ci --prefer-offline --no-audit --no-fund && npm run build
endef

define Package/rg500l-webui/conffiles
/etc/config/rg_ap_status
endef

define Package/rg500l-webui/install
	$(INSTALL_DIR) $(1)/www/rg500l-webui $(1)/usr/libexec/rg500l-webui
	$(CP) $(PKG_BUILD_DIR)/dist/. $(1)/www/rg500l-webui/
	# uhttpd serves public assets only when the other-read bit is set.
	find $(1)/www/rg500l-webui -type d -exec chmod 0755 {} +
	find $(1)/www/rg500l-webui -type f -exec chmod 0644 {} +
	$(CP) ./files/. $(1)/
	$(INSTALL_DIR) $(1)/usr/share/rg500l-webui/licenses
	$(INSTALL_DATA) ./frontend/NOTICE $(1)/usr/share/rg500l-webui/
	$(INSTALL_DATA) ./frontend/LICENSE ./frontend/licenses/* $(1)/usr/share/rg500l-webui/licenses/
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/node_modules/vue/LICENSE $(1)/usr/share/rg500l-webui/licenses/vue.txt
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/node_modules/vue-router/LICENSE $(1)/usr/share/rg500l-webui/licenses/vue-router.txt
	$(INSTALL_BIN) ./legacy-index.sh $(1)/usr/libexec/rg500l-webui/legacy-index
	$(INSTALL_BIN) ./home-index.uc $(1)/usr/libexec/rg500l-webui/home-index
	$(INSTALL_DATA) $(TOPDIR)/feeds/luci/modules/luci-base/root/www/index.html $(1)/usr/libexec/rg500l-webui/luci-index.html
endef

define Package/rg500l-webui/postinst
#!/bin/sh
[ -z "$${IPKG_INSTROOT}" ] || exit 0
helper=/usr/libexec/rg500l-webui
"$$helper/legacy-index" /www/index.html "$$helper/luci-index.html" || exit 1
"$$helper/home-index" install || exit 1
if /etc/init.d/rpcd running; then /etc/init.d/rpcd reload || exit 1; fi
if /etc/init.d/uhttpd running; then /etc/init.d/uhttpd reload; fi
endef

define Package/rg500l-webui/prerm
#!/bin/sh
[ -z "$${IPKG_INSTROOT}" ] || exit 0
/usr/libexec/rg500l-webui/home-index remove || exit 1
if /etc/init.d/uhttpd running; then /etc/init.d/uhttpd reload; fi
endef

$(eval $(call BuildPackage,rg500l-webui))
