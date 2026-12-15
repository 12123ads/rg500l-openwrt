#!/usr/bin/env bash
# Prepare only the toolchain and the patched Linux tree for the diagnostic boot.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -B -m kernel.fetch
mkdir -p work/rgkernel
. kernel/env.sh
archive="work/upstream/${linux##*/}.tar.xz"
sdk=$(awk '$2 ~ /^openwrt-sdk-.*tar.zst$/ {print $2}' kernel/inputs.sha256)
lzma=work/upstream/530-jffs2_make_lzma_available.patch
tmp=$(mktemp -d "$out/setup.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
if [[ ! -x "$STAGING_DIR/host/bin/apk" || ! -x "$STAGING_DIR/host/bin/bc" || ! -x "${CROSS_COMPILE}gcc" ]]; then
    mkdir -p "$out/sdk"
    tar --zstd -xf "work/upstream/$sdk" --strip-components=1 -C "$out/sdk" --wildcards \
        '*/staging_dir/toolchain-*' '*/staging_dir/host/lib/*' '*/staging_dir/host/bin/*bc*' '*/staging_dir/host/bin/*apk*'
fi
grep '  linux-' kernel/inputs.sha256 >"$tmp/inputs"
sha256sum "$lzma" kernel/mt6890-usb.h kernel/patches/*.patch kernel/clock/* >>"$tmp/inputs"
find kernel/src -type f -print0 |sort -z |xargs -0 sha256sum >>"$tmp/inputs"
if ! cmp -s "$tmp/inputs" "$linux/.rg-inputs"; then
    mkdir "$tmp/tree"
    tar -xf "$archive" -C "$tmp/tree" --strip-components=1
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
