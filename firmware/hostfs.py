"""Shared host-side paths and atomic file installation for LuCI and resident boot."""
import os
from pathlib import Path
import tempfile

from kernel.mtk import require

MENU = "usr/share/luci/menu.d/luci-app-rg500l.json"
TARGET = "target-aarch64_cortex-a53_musl"


def put(path, data, mode=0o644):
    require(path.resolve() == path, "unsafe installation path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)
