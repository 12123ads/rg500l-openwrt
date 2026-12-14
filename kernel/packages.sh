#!/usr/bin/env bash
# Only the signed OpenWrt snapshot feeds. No modules or vendor filesystem.
set -euo pipefail
cd "$(dirname "$0")/.."
. kernel/env.sh
here=$PWD
cd work/upstream
awk '$2 ~ /^downloads\/(base|target)\// {print}' ../../mainline/inputs.sha256 | sha256sum -c --quiet -
tmp=$(mktemp -d "$out/apk.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp"/{cache,keys,system}
cp "$here/mainline/keys/openwrt-snapshots.pub" "$tmp/keys/openwrt-snapshots.pem"
"$STAGING_DIR/host/bin/apk" --keys-dir "$tmp/keys" --arch aarch64_cortex-a53 \
    --repositories-file /dev/null --no-network -X "$PWD/downloads/target/packages.adb" \
    -X "$PWD/downloads/base/packages.adb" --root "$tmp/system" --no-logfile --cache-dir "$tmp/cache" \
    add --usermode --initdb --no-scripts busybox ubus ubusd uci procd logd netifd jsonfilter dnsmasq uhttpd
test "$(grep -c '^P:' "$tmp/system/lib/apk/db/installed")" = 28
test ! -e "$tmp/system/lib/modules"
if [[ -d "$out/apks" ]]; then mv "$out/apks" "$tmp/previous"; fi
mv "$tmp/system" "$out/apks"
