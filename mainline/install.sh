#!/usr/bin/env bash
# Resolve and authenticate the complete APK set locally, including the BSP module package.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(dirname "$here")
cd "$root/work/upstream"
sha256sum --quiet -c "$here/inputs.sha256"
apk=$PWD/sdk/staging_dir/host/bin/apk
key=$root/private/mainline/private-key.pem
tmp=$(mktemp -d "$PWD/install.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp"/{keys,local,system,kmods/lib,cache}
cp "$here/keys/openwrt-snapshots.pub" "$tmp/keys/openwrt-snapshots.pem"
cp "$root/private/mainline/public-key.pem" "$tmp/keys/"
cp compiled/*.apk "$tmp/local/"
python3 - "$tmp" "$root" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from mainline.image import base_images, fw, fs
tmp=Path(sys.argv[1])
data=base_images()[42]
sq=tmp/'bsp.sqfs'
sq.write_bytes(fw.squash_payload(data))
fs.extract(sq,tmp/'bsp')
PY
cp -a "$tmp/bsp/lib/modules" "$tmp/kmods/lib/"
"$apk" mkpkg -I name:rg500l-kernel-modules -I version:5.15.150-r1 -I arch:aarch64_cortex-a53 \
    -I 'provides:kmod-nft-core=5.15.150-r1 kmod-nft-fib=5.15.150-r1 kmod-nft-nat=5.15.150-r1 kmod-nft-offload=5.15.150-r1' \
    -F "$tmp/kmods" --sign-key "$key" -o "$tmp/local/rg500l-kernel-modules-5.15.150-r1.apk"
(cd "$tmp/local"; "$apk" --keys-dir "$tmp/keys" mkndx --sign "$key" --output packages.adb *.apk)
repos=(-X "$tmp/local/packages.adb")
for feed in target base luci packages; do repos+=(-X "$PWD/downloads/$feed/packages.adb"); done
mapfile -t pkgs < <(tr -s '[:space:]' '\n' < "$here/packages" |sed '/^$/d')
"$apk" --keys-dir "$tmp/keys" --arch aarch64_cortex-a53 --repositories-file /dev/null --no-network \
    "${repos[@]}" --root "$tmp/system" --no-logfile --cache-dir "$tmp/cache" \
    add --usermode --initdb --no-scripts "${pkgs[@]}"
test "$(grep -c '^P:' "$tmp/system/lib/apk/db/installed")" = 106
if [[ -d system ]]; then mv system "$tmp/obsolete"; fi
mv "$tmp/system" system
