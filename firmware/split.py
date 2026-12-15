"""Apply SoC Kconfig glue with OpenWrt, then MAC-specific hunks with the matching PCS."""
from . import TOP


def split(board):
    source = TOP/"kernel/patches/982-rg500l-net.patch"
    raw = source.read_text()
    start = raw.index("--- a/drivers/net/ethernet/mediatek/Makefile\n")
    end = raw.index("--- a/drivers/pinctrl/mediatek/Kconfig\n")
    soc = board/"patches-6.18"/source.name
    soc.write_text(raw[:start]+raw[end:])
    (board/"ethernet.patch").write_text(raw[start:end])
    # Old generated patches are superseded only in the private build tree.
    for prev in ("982-ethernet.patch","985-dsa-optional.patch"):
        (soc.parent/prev).unlink(missing_ok=True)


if __name__=="__main__":
    from .image import TREE
    split(TREE/"target/linux/mediatek/mt6890")
