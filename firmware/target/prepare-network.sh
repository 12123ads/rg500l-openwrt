#!/usr/bin/env bash
# Reset only these subtarget drivers to Linux 6.18.67, then apply the
# standalone MT6890 Ethernet implementation and the OpenWrt API change.
set -euo pipefail
archive=$1
linux=$2
here=$(cd "$(dirname "$0")" && pwd)
tar -xJf "$archive" -C "$linux" --strip-components=1 \
    linux-6.18.67/drivers/net/phy/realtek/ \
    linux-6.18.67/drivers/net/ethernet/mediatek/ \
    linux-6.18.67/include/linux/soc/mediatek/mtk_wed.h \
    linux-6.18.67/drivers/net/pcs/pcs-mtk-lynxi.c \
    linux-6.18.67/include/linux/pcs/pcs-mtk-lynxi.h
for change in ethernet.patch ppe-api.diff med-ethernet.patch; do
    patch --batch --fuzz=0 -p1 -d "$linux" <"$here/$change"
done
