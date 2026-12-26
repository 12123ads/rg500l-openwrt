"""Build the native diagnostic feed and the release's writable-layer package set."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .image import TARGET, TREE
from . import WORK
from kernel.mtk import require


def sign_repository(root, keys):
    apk = TREE / "staging_dir/host/bin/apk"
    inputs = sorted(root.glob("*.apk"))
    require(inputs, "empty offline repository")
    common = [apk, "--no-network", "--keys-dir", keys]
    subprocess.run([*common, "verify", *inputs], check=True)
    subprocess.run([*common, "mkndx", "--sign-key", TREE / "private-key.pem",
                    "--output", root / "packages.adb", *inputs], check=True)
    subprocess.run([*common, "verify", root / "packages.adb"], check=True)


def provision(overlay=None):
    if overlay is None:
        overlay = TREE / "files"
    key = TREE / "private-key.pem"
    key.chmod(0o600)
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
        sign_repository(root, keys)
        if repository.exists():
            repository.rename(tmp/"old")
        root.rename(repository)
    settings = overlay / "etc/apk/repositories.d"
    settings.mkdir(parents=True,exist_ok=True)
    # This is a private target, not a published snapshot package directory.
    (settings/"distfeeds.list").write_text("/usr/share/rg500l/packages/packages.adb\n")
    print("PASS: private, signed, ABI-matched ethtool feed")


def release_addons(output):
    output = Path(output).absolute()
    require(output.parent.is_dir() and not os.path.lexists(output), "choose a new offline package directory")
    root = TREE / "build_dir" / TARGET / "root-mediatek"
    keys = root / "etc/apk/keys"
    built = TREE / "staging_dir/packages/mediatek"
    apk = TREE / "staging_dir/host/bin/apk"
    base = [apk, "--no-network", "--root", root, "--keys-dir", keys, "--repositories-file", "/dev/null"]
    query = ["query", "--format", "json", "--fields", "name,version"]

    def versions(args):
        return {p["name"]: p["version"] for p in json.loads(subprocess.check_output(args))}

    installed = versions([*base, *query, "--from", "installed", "*"])
    targets = ["luci-theme-argon", "luci-i18n-argon-config-zh-cn", "netbird", "wget-ssl",
               "mihomo-meta", "luci-app-nikki", "luci-i18n-nikki-zh-cn",
               "ttyd", "luci-app-ttyd", "luci-i18n-ttyd-zh-cn",
               "librespeed-cli", "librespeed-common", "luci-app-librespeed", "librespeed-go"]
    if "rg500l-webui" not in installed:
        targets.append("rg500l-webui")
    if "rg500l-ratelimit" not in installed:
        targets.append("rg500l-ratelimit")
    solved = versions([*base, "-X", (built / "packages.adb").as_uri(), *query, "--recursive", *targets])
    require(all(n in solved for n in targets), "incomplete offline package selection")
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        stage = Path(folder) / "packages"
        stage.mkdir()
        for n, version in sorted(solved.items()):
            if n in installed:
                require(installed[n] == version, "offline set would replace ROM package " + n)
            else:
                shutil.copy2(built / f"{n}-{version}.apk", stage)
        sign_repository(stage, keys)
        requested = [f"{n}={solved[n]}" for n in targets]
        subprocess.run([*base, "-X", (stage / "packages.adb").as_uri(), "add", "--simulate", *requested], check=True)
        (stage / "install.world").write_text("\n".join(requested) + "\n")
        sums = []
        for file in sorted(stage.iterdir()):
            with file.open("rb") as stream:
                sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {file.name}\n")
        (stage / "files.sha256").write_text("".join(sums))
        stage.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--addons", type=Path)
    args = parser.parse_args()
    if args.addons is None:
        provision()
    else:
        release_addons(args.addons)
