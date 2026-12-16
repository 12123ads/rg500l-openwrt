"""Put only the approved local modem runtime in OpenWrt's private files overlay."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from . import PRIVATE, WORK, vendor
from kernel.mtk import require


def verify(directory):
    manifest=json.loads((PRIVATE/"vendor.json").read_text())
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


def install_model(profile, source, system):
    from .full import runtime

    dest = system / "opt/rg500l/vendor"
    if profile == "management":
        require(source is None and not os.path.lexists(dest), "unexpected modem runtime")
        return
    require(profile == "cellular" and source is not None, "missing model runtime")
    runtime.install(source, dest)


def install(cellular):
    root=WORK/"openwrt/files/opt/rg500l"
    root.mkdir(parents=True,exist_ok=True)
    require(root.resolve()==root,"unsafe OpenWrt staging path")
    output=root/"vendor"
    require(not output.is_symlink(),"unexpected vendor link")
    if cellular:
        vendor.build()
        verify(vendor.RUNTIME)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        temp=Path(tmp)
        if cellular:
            shutil.copytree(vendor.RUNTIME,temp/"new",symlinks=True)
            verify(temp/"new")
        if output.exists():
            output.rename(temp/"previous")
        if cellular:
            (temp/"new").rename(output)
    print("OpenWrt private overlay:", "verified cellular runtime" if cellular else "management only")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile",choices=("management","cellular"))
    install(p.parse_args().profile=="cellular")
