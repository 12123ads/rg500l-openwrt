#!/usr/bin/env bash
# Recreate a patched kernel tree without touching OpenWrt's pinned tree.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p work/rgkernel
. kernel/env.sh
version_file=mainline/openwrt/target/linux/generic/kernel-6.18
version=6.18$(awk '/^LINUX_VERSION-6.18 /{print $3}' "$version_file")
archive=linux-$version.tar.xz
test "$linux" = "$out/linux-$version"
hash=$(awk '/^LINUX_KERNEL_HASH-6.18.67 /{print $3}' "$version_file")
test "${#hash}" = 64
sdk=$(awk '$2 ~ /^openwrt-sdk-.*tar.zst$/ {print $2}' mainline/inputs.sha256)
test -f "work/upstream/$sdk" || { echo 'Populate the locked SDK with make mainline-prepare' >&2; exit 1; }
(cd work/upstream; grep '  openwrt-sdk-' ../../mainline/inputs.sha256 |sha256sum -c -)
tmp=$(mktemp -d "$out/setup.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
if [[ ! -f "$out/$archive" ]]; then
    curl -fLSs --retry 3 --connect-timeout 15 --proto '=https' -o "$tmp/$archive" \
        "https://cdn.kernel.org/pub/linux/kernel/v6.x/$archive"
    echo "$hash  $tmp/$archive" |sha256sum -c -
    mv "$tmp/$archive" "$out/"
fi
echo "$hash  $out/$archive" |sha256sum -c -
if [[ ! -x "$STAGING_DIR/host/bin/apk" || ! -x "$STAGING_DIR/host/bin/bc" || ! -x "${CROSS_COMPILE}gcc" ]]; then
    mkdir -p "$out/sdk"
    tar --zstd -xf "work/upstream/$sdk" --strip-components=1 -C "$out/sdk" --wildcards \
        '*/staging_dir/toolchain-*' '*/staging_dir/host/lib/*' '*/staging_dir/host/bin/*bc*' '*/staging_dir/host/bin/*apk*'
fi
lzma=mainline/openwrt/target/linux/generic/pending-6.18/530-jffs2_make_lzma_available.patch
sha256sum "$lzma" kernel/mt6890-usb.h kernel/patches/*.patch kernel/clock/* "$version_file" >"$tmp/inputs"
find kernel/src -type f -print0 |sort -z |xargs -0 sha256sum >>"$tmp/inputs"
if ! cmp -s "$tmp/inputs" "$linux/.rg-inputs"; then
    mkdir "$tmp/tree"
    tar -xf "$out/$archive" -C "$tmp/tree" --strip-components=1
    for p in "$lzma" kernel/patches/*.patch; do
        patch --batch --fuzz=0 -p1 -d "$tmp/tree" <"$p"
    done
    cp kernel/clock/*.c "$tmp/tree/drivers/clk/mediatek/"
    cp kernel/clock/*.h "$tmp/tree/include/dt-bindings/clock/"
    cp kernel/mt6890-usb.h "$tmp/tree/drivers/pmdomain/mediatek/"
    cp -a kernel/src/. "$tmp/tree/"
    cp "$tmp/inputs" "$tmp/tree/.rg-inputs"
    if [[ -e "$linux" ]]; then mv "$linux" "$tmp/previous"; fi
    mv "$tmp/tree" "$linux"
fi
touch "$out/initramfs.list"
