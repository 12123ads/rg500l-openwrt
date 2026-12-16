"""Board support and host tools for OpenWrt on RG500L-EU."""
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
HERE = TOP / "firmware"
WORK = TOP / "work/firmware"
PRIVATE = TOP / "private/firmware"
MODEL_VERSION = 6
