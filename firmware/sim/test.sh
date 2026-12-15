#!/usr/bin/env bash
# Throwaway QEMU instance, no disks, no external devices and no network.
set -euo pipefail
cd "$(dirname "$0")/../.."
export ARCH=arm64
tree="$PWD/work/firmware/openwrt"
export STAGING_DIR="$tree/staging_dir"
export PATH="$STAGING_DIR/host/bin:$PATH"
export CROSS_COMPILE="$(echo "$STAGING_DIR"/toolchain-aarch64_*/bin)/aarch64-openwrt-linux-"
run="$PWD/work/firmware/sim"
mkdir -p "$run"
"${CROSS_COMPILE}gcc" -Os -static -s -Wall -Wextra -Werror -o "$run/init" firmware/sim/init.c
echo factory >"$run/network"
cat >"$run/list" <<END
dir /dev 755 0 0
nod /dev/console 600 0 0 c 5 1
dir /sys 755 0 0
dir /proc 755 0 0
dir /base 755 0 0
dir /data 755 0 0
dir /merged 755 0 0
file /base/network $run/network 644 0 0
file /init $run/init 755 0 0
END
kernel=${1:-work/firmware/sim/linux}
"$kernel/usr/gen_init_cpio" "$run/list" |gzip -9 >"$run/initramfs.gz"
qemu="$PWD/work/qemu/usr"
cmd=(qemu-system-aarch64)
if [[ -x "$qemu/bin/qemu-system-aarch64" ]]; then
    cmd=(env "LD_LIBRARY_PATH=$qemu/lib" "$qemu/bin/qemu-system-aarch64" -L "$qemu/share/qemu")
fi
timeout -k 3 180 "${cmd[@]}" -machine virt,gic-version=3 -cpu cortex-a55 -smp 4 -m 768 \
    -nodefaults -nographic -no-reboot -monitor none -serial stdio -nic none \
    -kernel "$kernel/arch/arm64/boot/Image" -initrd "$run/initramfs.gz" \
    -append 'console=ttyAMA0 earlycon panic=2 rgtest=nandsim nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 nandsim.overridesize=10 nandsim.bch=12' >"$run/console.log" 2>&1 || {
    tail -n 20 "$run/console.log"; exit 1;
}
grep 'RG-NAND' "$run/console.log"
grep -q 'RG-NAND PASS' "$run/console.log" || { tail -n 15 "$run/console.log";exit 1; }
