"""Put only the approved local modem runtime in OpenWrt's private files overlay."""
import hashlib
import os
from pathlib import Path
import tempfile

from . import WORK, vendor
from kernel.mtk import require


def verify(directory, manifest):
    missing={f"usr/bin/{n}" for n in vendor.SERVICES+vendor.CLIENTS}-manifest.keys()
    require(not missing, "runtime missing "+str(missing))
    expected=set(manifest)|{"var","usr/lib64"}
    actual={p.relative_to(directory).as_posix() for p in directory.rglob("*")
            if p.is_symlink() or not p.is_dir()}
    require(expected==actual, "unexpected contents in private modem runtime")
    for name in ("var","usr/lib64"):
        require(os.readlink(directory/name)=={"var":"tmp","usr/lib64":"lib"}[name],name)
    for name,meta in manifest.items():
        p=directory/name
        require(p.resolve(strict=True).is_relative_to(directory.resolve()),"unsafe runtime entry")
        if "link" in meta:
            require(p.is_symlink() and not p.readlink().is_absolute()
                    and vendor.target(name,os.readlink(p))==meta["link"],"link "+name)
        else:
            require(p.is_file() and not p.is_symlink() and
                    hashlib.sha256(p.read_bytes()).hexdigest()==meta["sha256"],"digest "+name)


def install():
    root = WORK / "openwrt/files/opt/rg500l"
    root.mkdir(parents=True, exist_ok=True)
    require(root.resolve() == root, "unsafe OpenWrt staging path")
    output = root / "vendor"
    require(not output.is_symlink(), "unexpected vendor link")
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        temp = Path(name)
        staged = temp / "new"
        manifest = vendor.build(staged)
        verify(staged, manifest)
        if output.exists():
            output.rename(temp / "previous")
        staged.rename(output)
    print("Installed authenticated same-unit cellular runtime")


if __name__ == "__main__":
    install()
