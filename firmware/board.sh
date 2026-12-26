#!/usr/bin/env bash
# Install the RG500L subtarget into an extracted OpenWrt tree.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -n ${RG_FULL_PROFILE:-} || ${RG_MODEL_BASE:-0} != 0 ]]; then
    echo "Unsupported legacy build profile" >&2
    exit 1
fi
slot=${RG_SLOT:-a}
case "$slot" in a|b) ;; *) echo "RG_SLOT must be a or b" >&2; exit 2;; esac
pcie_port=${RG_PCIE_PORT:-}
case "$pcie_port" in ''|[0-3]) ;; *) echo "RG_PCIE_PORT must be empty or a single port 0-3" >&2; exit 2;; esac
serial=${RG_SERIAL:-40}
case "$serial" in ''|0*|*[!0-9]*) echo "RG_SERIAL must be a v2 serial" >&2; exit 2;; esac
if [[ $serial == 39 ]] && ! grep -qx 'CONFIG_RG500L_MED_RESIDENT=y' firmware/target/config-6.18; then
    echo "Release 39 is MED-only; build it on the med branch" >&2
    exit 2
fi
usb_speed=${RG_USB_MAXIMUM_SPEED:-high-speed}
case "$usb_speed" in high-speed|super-speed) ;; *) echo "RG_USB_MAXIMUM_SPEED must be high-speed or super-speed" >&2; exit 2;; esac
tree=$PWD/work/firmware/openwrt
platform=$tree/target/linux/mediatek
board=$platform/mt6890
drivers=$board/files/drivers
mkdir -p "$tree/files" "$board/dts" "$board/patches-6.18" "$drivers/clk/mediatek" \
    "$drivers/pmdomain/mediatek" "$drivers/mtd/nand/raw" \
    "$board/files/include/dt-bindings/clock" "$tree/dl"
sed -i 's/^SUBTARGETS:=filogic /SUBTARGETS:=mt6890 filogic /' "$platform/Makefile"
cp firmware/target/{target.mk,config-6.18} "$board/"
cp firmware/target/mt6890.mk "$platform/image/"
# The board sources are generated: drop everything an earlier build or an
# earlier trial left behind so no orphaned driver, patch or header survives.
rm -rf "$board/patches-6.18" "$drivers" "$board/files/include"
mkdir -p "$board/patches-6.18" "$drivers/clk/mediatek" "$drivers/pmdomain/mediatek" \
    "$drivers/mtd/nand/raw" "$board/files/include/dt-bindings/clock"
cp kernel/rg500l.dts kernel/*.dtsi "$board/dts/"
printf '\n/include/ "controls.dtsi"\n/include/ "ports.dtsi"\n' >> "$board/dts/rg500l.dts"
if [[ $usb_speed == super-speed ]]; then
    printf '/include/ "mt6890-usb3.dtsi"\n' >> "$board/dts/rg500l.dts"
fi
if [[ -n $pcie_port ]]; then
    printf '/include/ "ports-pcie%s.dtsi"\n' "$pcie_port" >> "$board/dts/rg500l.dts"
    install -Dm700 firmware/target/pcie-trial.sh "$tree/files/usr/sbin/rg-pcie-trial"
else
    rm -f "$tree/files/usr/sbin/rg-pcie-trial"
fi
cp -a kernel/src/. "$board/files/"
install -d "$drivers/soc/mediatek/rg500l-thermal"
cp firmware/pmif/{Makefile,board.h,soc.h,lvts-v5.h,frequency.h,interrupts.h,snapshot.h,once.h,ntc.h,leds.h,md-rails.h,usb-rail.h,rg500l-{soc,freq,pmif,ntc}.c} \
    "$drivers/soc/mediatek/rg500l-thermal/"
# The factory kernel read this unit's 12-byte MT6330 temperature cell.
# Its 16-byte LK device identity precedes the cell in the firmware record.
cal=private/firmware/original/mt6330-thermal.bin
printf '%s  %s\n' d617763ebc232295d1afcfaf347ae20ba48a8551a47aec735fb2930cbac74023 "$cal" | sha256sum -c --status
install -Dm644 "$cal" "$board/files/firmware/rg500l/mt6330-thermal.bin"
# One AB256 write table per slot, compiled into the NAND driver. The runtime
# manager still rejects every write outside a signed AB transaction.
python3 -B -m firmware.mtdpolicy --parts-header --slot "$slot" --serial "$serial" \
    > "$drivers/mtd/nand/raw/rg500l-parts.h"
# PPE forwarding is the shipping data path: build the driver in and advertise
# the production property. The RAM-only learn/probe lab is not part of it.
printf '\n&{/ethernet@15100000} { rg500l,ppe-forward; };\n' >>"$board/dts/rg500l.dts"
# Only the local rootfs apk transaction needs UID 0 for fchownat. Source
# extraction, compilation and packaging must keep the caller's real UID.
sed -Ei 's|^  (unshare --map-root-user --net -- )?\$\(FAKEROOT\) \$\(STAGING_DIR_HOST\)/bin/apk |  unshare --map-root-user -- $(FAKEROOT) $(STAGING_DIR_HOST)/bin/apk |' "$tree/include/rootfs.mk"
rm -f "$tree/files/etc/rg500l-trial" "$tree/files/lib/preinit/01_rg500l_trial"
cp kernel/clock/*.c "$drivers/clk/mediatek/"
cp kernel/clock/*.h "$board/files/include/dt-bindings/clock/"
cp kernel/mt6890-usb.h "$drivers/pmdomain/mediatek/"
cp kernel/patches/*.patch "$board/patches-6.18/"
cp -a firmware/files/. "$tree/files/"
install -Dm755 firmware/pmif/clock.init "$tree/files/etc/init.d/rg-rtc"
install -d "$tree/files/etc/rc.d"
ln -sfn ../init.d/rg-rtc "$tree/files/etc/rc.d/S11rg-rtc"
ln -sfn ../init.d/rg-schedule "$tree/files/etc/rc.d/S96rg-schedule"
ln -sfn ../init.d/rg-panel "$tree/files/etc/rc.d/S97rg-panel"
patch -s --batch --fuzz=0 -o "$tree/files/etc/init.d/sysfixtime" \
    "$tree/package/base-files/files/etc/init.d/sysfixtime" < firmware/target/mt6330-sysfixtime.patch
chmod 755 "$tree/files/etc/init.d/sysfixtime"
install -d "$tree/files/sbin"
patch -s --batch --fuzz=0 -o "$tree/files/sbin/sysupgrade" \
    "$tree/package/base-files/files/sbin/sysupgrade" < firmware/target/sysupgrade-backup-umask.patch
chmod 755 "$tree/files/sbin/sysupgrade"
# The standalone frontend builds from its source package. Keep host dependency
# directories out of the generated checkout, as for a linked OpenWrt feed.
for pkg in firmware/packages/*; do
    if [[ ${pkg##*/} == rg500l-webui ]]; then
        ln -sfnT "$PWD/$pkg" "$tree/package/rg500l-webui"
    else
        cp -a "$pkg" "$tree/package/"
    fi
done
sh firmware/packages/rg500l-webui/legacy-index.sh "$tree/files/www/index.html"
# The reproducible image fixes the apk database mtime. Include the release
# batch in LuCI's native resource token while retaining package update times.
luci_runtime=usr/share/ucode/luci/runtime.uc
mkdir -p "$tree/files/${luci_runtime%/*}"
patch -s --batch --fuzz=0 -o "$tree/files/$luci_runtime" \
    work/firmware/luci/modules/luci-base/ucode/runtime.uc < firmware/target/luci-release-resources.patch
upnp_view=www/luci-static/resources/view/upnp/upnp.js
mkdir -p "$tree/files/${upnp_view%/*}"
patch -s --batch --fuzz=0 -o "$tree/files/$upnp_view" \
    "work/firmware/luci/applications/luci-app-upnp/htdocs/${upnp_view#www/}" < firmware/target/luci-upnp-private.patch
# The overview keeps only the root and tmp figures; per-mount rows repeat
# storage already shown by the board page and other mounts as raw devices.
storage_view=www/luci-static/resources/view/status/include/25_storage.js
mkdir -p "$tree/files/${storage_view%/*}"
patch -s --batch --fuzz=0 -o "$tree/files/$storage_view" \
    "work/firmware/luci/modules/luci-mod-status/htdocs/${storage_view#www/}" < firmware/target/luci-storage-overview.patch
chmod 0644 "$tree/files/$storage_view"
for service in dnsmasq odhcpd; do
    pkg_dir="$tree/package/network/services/$service"
    patch -s --batch --fuzz=0 -o "$pkg_dir/files/rg500l-$service.init" \
        "$pkg_dir/files/$service.init" < "firmware/target/$service-usb-sharing.patch"
    sed -i "s|\./files/$service.init |./files/rg500l-$service.init |" "$pkg_dir/Makefile"
done
sed -i 's/^PKG_RELEASE:=21$/PKG_RELEASE:=22/' "$tree/package/network/services/dnsmasq/Makefile"
sed -i 's/^PKG_RELEASE:=2$/PKG_RELEASE:=3/' "$tree/package/network/services/odhcpd/Makefile"
install -Dm644 firmware/target/fw4-usb-sharing.patch "$tree/package/network/config/firewall4/patches/980-rg-usb-sharing.patch"
install -Dm644 firmware/target/fw4-ratelimit.patch "$tree/package/network/config/firewall4/patches/981-rg-ratelimit.patch"
sed -i '/^PKG_NAME:=firewall4$/{n;s/^PKG_RELEASE:=[12]$/PKG_RELEASE:=3/;}' "$tree/package/network/config/firewall4/Makefile"
install -Dm644 firmware/target/uci-commit-lock.patch "$tree/package/system/uci/patches/980-commit-target-lock.patch"
sed -i '/^PKG_NAME:=uci$/{n;s/^PKG_RELEASE:=1$/PKG_RELEASE:=2/;}' "$tree/package/system/uci/Makefile"
install -Dm644 firmware/target/procd-download.patch "$tree/package/system/procd/patches/980-rg-download.patch"
install -Dm644 firmware/target/fstools-rg500l-state.patch "$tree/package/system/fstools/patches/980-rg500l-state.patch"
if [[ ! -e "$tree/.config" || ${RESET_CONFIG:-0} == 1 ]]; then cp firmware/config "$tree/.config"; fi
printf 'r39359-16caa1fe55\n' >"$tree/version"
if [[ -f work/upstream/linux-6.18.67.tar.xz && ! -f "$tree/dl/linux-6.18.67.tar.xz" ]]; then cp --reflink=auto work/upstream/linux-6.18.67.tar.xz "$tree/dl/"; fi
# Split the Ethernet hunks applied after OpenWrt restores its upstream tree.
awk '/^--- a\/drivers\/net\/ethernet\/mediatek\/Makefile$/{mac=1}
     /^--- a\/drivers\/pinctrl\/mediatek\/Kconfig$/{mac=0}
     mac {print > ethernet; next} {print > soc}' \
    ethernet="$board/ethernet.patch" soc="$board/patches-6.18/982-rg500l-net.patch" \
    kernel/patches/982-rg500l-net.patch
# Ethernet is restored after kernel patching; apply MED after the board/PPE delta.
awk '/^--- a\/drivers\/net\/ethernet\/mediatek\//{ethernet=1}
     /^--- a\// && !/^--- a\/drivers\/net\/ethernet\/mediatek\//{ethernet=0}
     ethernet {print > eth; next} {print > soc}' \
    eth="$board/med-ethernet.patch" soc="$board/patches-6.18/986-med.patch" \
    kernel/patches/986-med.patch
cp -a firmware/target/base-files "$board/"
# OpenWrt uses the first compatible for board identification.
sed -i 's/"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"/"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"/' "$board/dts/phy13.dtsi"
sed -i 's/ ubi.mtd=28 ubi.block=0,0//g' "$board/dts/rg500l.dts"
cp firmware/target/{prepare.mk,prepare-network.sh,ppe-api.diff} "$board/"
# prepare-network.sh runs after OpenWrt restores the upstream Ethernet tree.
# Always rebuild its patch input from scratch so a previous trial cannot leak.
printf '\n' >>"$board/ppe-api.diff"
cat firmware/target/mt6890-account.diff firmware/target/mt6890-ppe.diff >>"$board/ppe-api.diff"
if ! grep -q 'include $(PLATFORM_DIR)/mt6890/prepare.mk' "$platform/Makefile"; then
    sed -i '/^$(eval $(call BuildTarget))/i include $(PLATFORM_DIR)/mt6890/prepare.mk' "$platform/Makefile"
fi
