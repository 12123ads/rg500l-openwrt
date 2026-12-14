#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
. kernel/env.sh
"${CROSS_COMPILE}gcc" -std=gnu11 -Os -Wall -Wextra -Werror -static -s kernel/init.c -o "$out/init"
bash kernel/ramfs.sh >"$out/initramfs.list"
make -C "$linux" -j"${JOBS:-12}" Image
cp "$linux/arch/arm64/boot/Image" "$out/Image"
