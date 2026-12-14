#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/usr/bin:$PATH"
export STAGING_DIR="$PWD/work/sdk/staging_dir"
export CROSS_COMPILE="${CROSS_COMPILE:-$(echo "$STAGING_DIR"/toolchain-*/bin)/aarch64-openwrt-linux-}"
mkdir -p work/uboot
"${CROSS_COMPILE}gcc" -D_GNU_SOURCE -std=gnu11 -Wall -Wextra -Werror -Os -static -s recovery/{init,http,flash}.c -o work/uboot/init
python3 recovery/pack.py "$@"
