#!/usr/bin/env bash
# Build on the pinned LG6851F tree. The SDK supplies host tools and GCC, never its kernel.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
tree=$root/openwrt
export RG_SOURCE_ROOT="$tree/sources"
stamp=$(python3 -m rg500l.userspace)
mkdir -p work
cd work
sdk=openwrt-sdk-23.05.3-mediatek-filogic_gcc-12.3.0_musl.Linux-x86_64.tar.xz
fetch() {
    local file=$1 url=$2 sum=$3
    if [[ ! -f $file && -n ${RG_CACHE:-} && -f $RG_CACHE/$file ]]; then
        cp "$RG_CACHE/$file" "$file.tmp"
        printf '%s  %s\n' "$sum" "$file.tmp" | sha256sum -c -
        mv "$file.tmp" "$file"
    fi
    if [[ ! -f $file ]]; then
        curl -fL --retry 3 -o "$file.tmp" "$url"
        printf '%s  %s\n' "$sum" "$file.tmp" | sha256sum -c -
        mv "$file.tmp" "$file"
    fi
    printf '%s  %s\n' "$sum" "$file" | sha256sum -c -
}
fetch "$sdk" "https://downloads.openwrt.org/releases/23.05.3/targets/mediatek/filogic/$sdk" e51af2eff648e0f6ee8d8a918ed0973105a11daa9fe63e31eb52e315ca852fe5
fetch reference.tar.gz 'https://codeload.github.com/13179415360/openwrt-mt6990-lg6851f/tar.gz/a40df9a5afb46716dea799acea69f17480df4d82' 287dc0c54e1a392400d49eb7479d36bd67598cd3d91e001a7a10bc144bb47230
stage=$(mktemp -d "$PWD/compile-XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
out=$PWD/compiled
artifacts=$stage/artifacts
mkdir -p "$stage/base" "$stage/sdk" "$artifacts/bin"
tar -xzf reference.tar.gz --strip-components=1 -C "$stage/base"
tar -xJf "$sdk" --strip-components=1 -C "$stage/sdk" --wildcards '*/staging_dir' '*/include/cmake.mk'
cd "$stage/base"
mv ../sdk/staging_dir .
# Preserve opkg version syntax, ELF alignment and the older CMake header search.
patch -p1 --fuzz=0 <"$root/port/mt6890.patch"
cp ../sdk/include/cmake.mk include/
cp "$tree/include/rg-local.mk" include/
m=target/linux/mediatek
cp -a "$root/port/mt6890" "$m/"
cp "$root/port/mt6890.mk" "$m/image/"
cp -a "$tree/target/linux/gem6xxx/dts" "$m/mt6890/"
for p in libs/libubox libs/libjson-c libs/libnl-tiny utils/lua system/ubus system/uci system/ubox; do
    # Replace whole recipes, including patches. Never mix two recipe generations.
    mv "package/$p" "$stage/${p##*/}"
    cp -a "$tree/package/$p" "package/$p"
done
cp -a "$tree/package/rg500l" package/
cp "$root/port/rg500l.mk" .
config=$root/work/mt6890.config
if [[ -s "$config" ]]; then cp "$config" .config; else cp "$root/port/rg500l.config" .config; fi
make -j1 defconfig
if [[ ${1:-} == menuconfig ]]; then make -j1 menuconfig; fi
for p in rg500l-platform uci ubus ubox logd getrandom jshn; do
    grep -qx "CONFIG_PACKAGE_$p=y" .config || { echo "Missing required package: $p"; exit 1; }
done
grep -qx 'CONFIG_TARGET_mediatek_mt6890_DEVICE_quectel_rg500l-eu=y' .config
grep -qx 'CONFIG_TARGET_ARCH_PACKAGES="aarch64_cortex-a53"' .config
if [[ ${1:-} == defconfig || ${1:-} == menuconfig ]]; then
    cp .config "$config"
    exit 0
fi
make -j"${JOBS:-6}" -f rg500l.mk rg500l-packages
for p in uci ubus logd getrandom jshn rg500l-platform; do
    mapfile -t matches < <(find bin/packages -type f -name "${p}_*.ipk")
    [[ ${#matches[@]} = 1 ]] || { echo "Expected one new IPK for $p"; exit 1; }
    cp "${matches[0]}" "$artifacts/"
done
# The SDK executables use glibc. Extract only the binutils needed after this stage.
for cmd in objdump as objcopy; do
    tool=aarch64-openwrt-linux-musl-$cmd
    cp staging_dir/toolchain-*/bin/."$tool".bin "$artifacts/bin/$tool"
done
cp scripts/lg6851f_mkbootimg_v2.py "$artifacts/"
cp .config "$artifacts/sdk.config"
keydir=$(cd "$root" && python3 -c 'from rg500l.firmware import KEYS; print(KEYS)')
mkdir -p "$keydir"
for name in ROOT_prvk.pem IMAGE_prvk.pem; do
    original="${keydir#"$root/work/reference/"}"/$name
    if [[ -f "$keydir/$name" ]]; then cmp "$original" "$keydir/$name"
    else install -m600 "$original" "$keydir/$name"; fi
done
(cd "$artifacts"; sha256sum *.ipk bin/* lg6851f_mkbootimg_v2.py sdk.config | tee SHA256SUMS)
test "$stamp" = "$(cd "$root" && python3 -m rg500l.userspace)" || { echo "Sources changed during compilation"; exit 1; }
mkdir -p "$out"
cp -a "$artifacts/." "$out/"
echo "$stamp" >"$out/source.sha256"
