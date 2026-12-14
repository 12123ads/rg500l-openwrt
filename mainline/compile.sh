#!/usr/bin/env bash
# Build only the user space changes since the locked OpenWrt package snapshot.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(dirname "$here")
cd "$root/work/upstream"
sha256sum -c --quiet "$here/inputs.sha256"
mkdir -p sdk
if [[ ! -x sdk/staging_dir/host/bin/apk ]]; then
    tar --zstd -xf openwrt-sdk-mediatek-filogic_gcc-15.3.0_musl.Linux-x86_64.tar.zst --strip-components=1 -C sdk
fi
tmp=$(mktemp -d "$PWD/compile.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cp -a "$here/openwrt/." "$tmp/"
cp -a sdk/staging_dir "$tmp/"
cd "$tmp"
patch -p1 --fuzz=0 < "$here/target.patch"
target=target/linux/mediatek
mkdir -p "$target/mt6890/dts" dl
cp "$here/target.mk" "$target/mt6890/"
cp "$here/mt6890.mk" "$target/image/"
cp "$root"/openwrt/target/linux/gem6xxx/dts/mt6890-rg500l-*.dts "$target/mt6890/dts/"
cp "$here/mt6890.config" .config
cp ../{libmd-1.3.0.tar.xz,libusb-1.0.30.tar.bz2,openssl-3.5.10.tar.gz} dl/
export SOURCE_DATE_EPOCH=1797201928
printf 'r39359-%.10s\n' "$(cat "$here/revision")" >version
openssl ecparam -name prime256v1 -genkey -noout -out private-key.pem
openssl ec -in private-key.pem -pubout -out public-key.pem
make -j1 defconfig
grep -Fx 'CONFIG_TARGET_PROFILE="DEVICE_quectel_rg500l-eu"' .config
grep -Fx 'CONFIG_TARGET_ARCH_PACKAGES="aarch64_cortex-a53"' .config
make -f "$here/packages.mk" -j"${JOBS:-8}" V=s
test -s staging_dir/target-aarch64_cortex-a53_musl/usr/lib/libmd.a
mkdir -p "$root/private/mainline"
install -m600 private-key.pem public-key.pem "$root/private/mainline/"
mkdir packages-out
cp bin/packages/aarch64_cortex-a53/base/*.apk packages-out/
if [[ -d ../compiled ]]; then mv ../compiled old-packages; fi
mv packages-out ../compiled
echo "MT6890 user space packages built"
