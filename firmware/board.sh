#!/usr/bin/env bash
# Install the RG500L subtarget into an extracted OpenWrt tree.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -n ${RG_FULL_PROFILE:-} || ${RG_MODEL_BASE:-0} != 0 ]]; then
    echo "Unsupported legacy build profile" >&2
    exit 1
fi
if [[ ${RG_TRIAL_PPE_PROBE:-0} == 1 && ${RG_TRIAL_PPE:-0} != 1 ]]; then
    echo "PPE probe needs the RAM-only PPE build" >&2
    exit 1
fi
tree=$PWD/work/firmware/openwrt
platform=$tree/target/linux/mediatek
board=$platform/mt6890
drivers=$board/files/drivers
mkdir -p "$tree/files" "$board/dts" "$board/patches-6.18" "$drivers/clk/mediatek" "$drivers/pmdomain/mediatek" "$board/files/include/dt-bindings/clock" "$tree/dl"
sed -i 's/^SUBTARGETS:=filogic /SUBTARGETS:=mt6890 filogic /' "$platform/Makefile"
cp firmware/target/{target.mk,config-6.18} "$board/"
# PSCI platform states are a separate RAM test. Never opt production in
# through an inherited shell variable.
if [[ ${RG_TRIAL_IDLE:-0} == 1 ]]; then
    sed -i 's/^# CONFIG_ARM_PSCI_CPUIDLE is not set$/CONFIG_ARM_PSCI_CPUIDLE=y/' "$board/config-6.18"
fi
cp firmware/target/mt6890.mk "$platform/image/"
cp kernel/rg500l.dts kernel/*.dtsi "$board/dts/"
printf '\n/include/ "controls.dtsi"\n/include/ "ports.dtsi"\n' >> "$board/dts/rg500l.dts"
restart_patch="$board/patches-6.18/987-rg500l-restart.patch"
if [[ ${RG_TRIAL_RESTART:-0} == 1 ]]; then
    if [[ ${RG_TRIAL_USB3:-0}${RG_TRIAL_SIM_EINT:-0}${RG_TRIAL_PPE:-0}${RG_TRIAL_RADIO_THERMAL:-0}${RG_TRIAL_IDLE:-0} != 00000 ]]; then
        echo "Normal restart trial needs a separate RAM build" >&2
        exit 1
    fi
    cp firmware/target/mt6890-restart.patch "$restart_patch"
    printf '\n&{/chosen} { rg500l,normal-restart-lab; };\n' >> "$board/dts/rg500l.dts"
elif [[ -e "$restart_patch" ]]; then
    rm "$restart_patch"
fi
usb3_patch="$board/patches-6.18/985-rg500l-usb3.patch"
if [[ ${RG_TRIAL_USB3:-0} == 1 ]]; then
    cp firmware/target/mt6890-usb3.patch "$usb3_patch"
    printf '/include/ "ports-usb3.dtsi"\n' >> "$board/dts/rg500l.dts"
elif [[ -e "$usb3_patch" ]]; then
    rm "$usb3_patch"
fi
eint_patch="$board/patches-6.18/986-rg500l-eint.patch"
if [[ ${RG_TRIAL_SIM_EINT:-0} == 1 ]]; then
    cp firmware/target/mt6890-eint.patch "$eint_patch"
    printf '/include/ "modem-eint.dtsi"\n' >> "$board/dts/rg500l.dts"
    sed -i '/^# CONFIG_SPMI is not set$/d; /^CONFIG_SPMI=/d' "$board/config-6.18"
    echo CONFIG_SPMI=y >> "$board/config-6.18"
elif [[ -e "$eint_patch" ]]; then
    rm "$eint_patch"
fi
cp -a kernel/src/. "$board/files/"
if [[ ${RG_TRIAL_PPE:-0} == 1 && ${RG_TRIAL_PPE_PROBE:-0} != 1 && ${RG_TRIAL_RADIO_THERMAL:-0} != 1 ]]; then
    printf '\n&{/chosen} { rg500l,ppe-forward-lab; };\n' >>"$board/dts/rg500l.dts"
fi
if [[ ${RG_TRIAL_PPE_PROBE:-0} == 1 ]]; then
    printf '\n&{/chosen} { rg500l,ppe-learn-lab; };\n' >>"$board/dts/rg500l.dts"
fi
if [[ ${RG_TRIAL_RADIO_THERMAL:-0} == 1 ]]; then
    printf '\nccci_all-y += rg500l_radio.o\n' >>"$drivers/misc/mediatek/eccci/Makefile"
    printf '\n&{/chosen} { rg500l,radio-thermal-lab; };\n' >>"$board/dts/rg500l.dts"
fi
cp kernel/clock/*.c "$drivers/clk/mediatek/"
cp kernel/clock/*.h "$board/files/include/dt-bindings/clock/"
cp kernel/mt6890-usb.h "$drivers/pmdomain/mediatek/"
cp kernel/patches/*.patch "$board/patches-6.18/"
cp -a firmware/files/. "$tree/files/"
cp -a firmware/packages/. "$tree/package/"
install -Dm644 firmware/target/procd-download.patch "$tree/package/system/procd/patches/980-rg-download.patch"
if [[ ! -e "$tree/.config" || ${RESET_CONFIG:-0} == 1 ]]; then cp firmware/config "$tree/.config"; fi
printf 'r39359-16caa1fe55\n' >"$tree/version"
if [[ -f work/upstream/linux-6.18.67.tar.xz && ! -f "$tree/dl/linux-6.18.67.tar.xz" ]]; then cp --reflink=auto work/upstream/linux-6.18.67.tar.xz "$tree/dl/"; fi
python3 -B -m firmware.split
cp -a firmware/target/base-files "$board/"
# OpenWrt uses the first compatible for board identification.
sed -i 's/"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"/"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"/' "$board/dts/phy13.dtsi"
sed -i 's/ ubi.mtd=28 ubi.block=0,0//g' "$board/dts/rg500l.dts"
cp firmware/target/{prepare.mk,prepare-network.sh,ppe-api.diff} "$board/"
# prepare-network.sh runs after OpenWrt restores the upstream Ethernet tree.
# Always rebuild its patch input from scratch, including when leaving the trial.
ppe_defaults="$tree/files/etc/uci-defaults/99-rg500l-ppe"
if [[ ${RG_TRIAL_PPE:-0} == 1 ]]; then
    printf '\n' >>"$board/ppe-api.diff"
    cat firmware/target/mt6890-account.diff firmware/target/mt6890-ppe.diff >>"$board/ppe-api.diff"
fi
if [[ ${RG_TRIAL_PPE:-0} == 1 && ${RG_TRIAL_PPE_PROBE:-0} != 1 ]]; then
    install -m755 firmware/native/99-rg500l-ppe "$ppe_defaults"
else
    rm -f "$ppe_defaults"
fi
if ! grep -q 'include $(PLATFORM_DIR)/mt6890/prepare.mk' "$platform/Makefile"; then
    sed -i '/^$(eval $(call BuildTarget))/i include $(PLATFORM_DIR)/mt6890/prepare.mk' "$platform/Makefile"
fi
