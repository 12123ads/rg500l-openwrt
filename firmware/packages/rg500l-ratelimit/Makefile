# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk
PKG_NAME:=rg500l-ratelimit
PKG_VERSION:=1.0
PKG_RELEASE:=4
PKG_LICENSE:=GPL-2.0-only
include $(INCLUDE_DIR)/package.mk

define Package/rg500l-ratelimit
  SECTION:=net
  CATEGORY:=Network
  TITLE:=RG500L per-client cellular bandwidth limits
  DEPENDS:=@TARGET_mediatek_mt6890 +rg500l-modem +tc-tiny +kmod-sched-core +kmod-sched-flower \
	+firewall4 +nftables-json +ip-full +rpcd +ucode +ucode-mod-fs +ucode-mod-uci +ucode-mod-ubus \
	+@BUSYBOX_CONFIG_FLOCK +@BUSYBOX_CONFIG_FSYNC +@BUSYBOX_CONFIG_SHA256SUM +luci-base
  EXTRA_DEPENDS:=rg500l-modem (>=1.0-r7), firewall4 (>=2026.11.08~3722eadc-r3), libuci20250120 (>=2026.03.12~74f6277a-r2)
endef

define Package/rg500l-ratelimit/conffiles
/etc/config/rg_ratelimit
endef

define Build/Prepare
	$(INSTALL_DIR) $(PKG_BUILD_DIR)
	$(CP) ./qdisc.c $(PKG_BUILD_DIR)/
endef

define Build/Compile
	$(TARGET_CC) $(TARGET_CPPFLAGS) $(TARGET_CFLAGS) -std=gnu11 -Wall -Wextra \
		-o $(PKG_BUILD_DIR)/rate-qdisc $(PKG_BUILD_DIR)/qdisc.c $(TARGET_LDFLAGS)
endef

define Package/rg500l-ratelimit/install
	$(CP) ./files/* $(1)/
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/rate-qdisc $(1)/usr/libexec/rg500l/rate-qdisc
	chmod 0700 $(1)/usr/libexec/rg500l/rate-qdisc
endef
define Package/rg500l-ratelimit/prerm
#!/bin/sh
[ -n "$$IPKG_INSTROOT" ] || /usr/libexec/rg500l/ratelimit stop >/dev/null || exit 1
endef

define Package/rg500l-ratelimit/postrm
#!/bin/sh
[ -z "$$IPKG_INSTROOT" ] || exit 0
export RG500L_RATE_COMMITTED=1
pending=/tmp/rg500l/ratelimit/reload-after-remove
if ! ucode /usr/share/firewall4/rg500l-offload-check.uc; then
	umask 077
	mkdir -p "$${pending%/*}" || exit 1
	: > "$$pending" || exit 1
	/sbin/fw4 reload || exit 1
	ucode /usr/share/firewall4/rg500l-offload-check.uc || exit 1
fi
rm -f "$$pending"
endef
$(eval $(call BuildPackage,rg500l-ratelimit))
