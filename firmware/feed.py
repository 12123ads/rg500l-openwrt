"""Create the small, signed offline feed used for hardware diagnostics."""
from pathlib import Path
import shutil
import subprocess
import tempfile

from .image import TREE
from . import WORK
from kernel.mtk import require


def provision(overlay=None):
    if overlay is None:
        overlay = TREE / "files"
    key = TREE / "private-key.pem"
    key.chmod(0o600)
    apk = TREE/"staging_dir/host/bin/apk"
    repository = overlay / "usr/share/rg500l/packages"
    repository.parent.mkdir(parents=True, exist_ok=True)
    base = TREE/"bin/packages/aarch64_cortex-a53/base"
    require(repository.parent.resolve()==repository.parent, "feed staging path")
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        tmp = Path(folder)
        root, keys = tmp/"feed", tmp/"keys"
        root.mkdir()
        keys.mkdir()
        shutil.copy(TREE/"public-key.pem",keys)
        for pkg in ("ethtool",):
            paths=list(base.glob(pkg+"-[0-9]*.apk"))
            require(len(paths)==1, "expected one local "+pkg)
            shutil.copy(paths[0],root)
        inputs=sorted(root.glob("*.apk"))
        subprocess.run([apk,"--keys-dir",keys,"verify",*inputs],check=True)
        subprocess.run([apk,"--keys-dir",keys,"mkndx","--sign",key,
                        "--output",root/"packages.adb",*inputs],check=True)
        subprocess.run([apk,"--keys-dir",keys,"verify",root/"packages.adb"],check=True)
        if repository.exists():
            repository.rename(tmp/"old")
        root.rename(repository)
    settings = overlay / "etc/apk/repositories.d"
    settings.mkdir(parents=True,exist_ok=True)
    # This is a private target, not a published snapshot package directory.
    (settings/"distfeeds.list").write_text("/usr/share/rg500l/packages/packages.adb\n")
    print("PASS: private, signed, ABI-matched ethtool feed")


if __name__=="__main__":
    provision()
