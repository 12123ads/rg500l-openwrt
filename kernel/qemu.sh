#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
. kernel/env.sh
qemu="$PWD/work/uboot/qemu/usr"
cmd=(qemu-system-aarch64)
if [[ -x "$qemu/bin/qemu-system-aarch64" ]]; then
    cmd=(env "LD_LIBRARY_PATH=$qemu/lib" "$qemu/bin/qemu-system-aarch64" -L "$qemu/share/qemu")
fi
timeout -k 3 35 "${cmd[@]}" -machine virt,gic-version=3 -cpu cortex-a55 -smp 4 -m 512 \
    -nodefaults -nographic -no-reboot -monitor none -serial stdio -nic none \
    -kernel "${1:-$out/Image}" -append 'console=ttyAMA0 earlycon panic=2 rgtest=qemu' >"$out/qemu.log" 2>&1 || {
    tail -25 "$out/qemu.log"; exit 1;
}
grep -F 'RG500L-PROBE pid=1 kernel=6.18.67-rg500l arch=aarch64 cpu=0-3 model=linux,dummy-virt' "$out/qemu.log"
grep -F 'RG500L-PROBE QEMU OK' "$out/qemu.log"
