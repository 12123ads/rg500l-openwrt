"""Fetch missing pinned inputs only. Never replace a changed local file."""

import hashlib
import subprocess
import tarfile
import tempfile
from pathlib import Path

from . import upstream

HERE = upstream.HERE
WORK = HERE.parent / "work/upstream"
MIRROR = "https://downloads.openwrt.org/snapshots/"
TARGET = "targets/mediatek/filogic/"
PACKAGES = "packages/aarch64_cortex-a53/"


def entries():
    result = {}
    for row in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = row.split("  ")
        path = Path(name)
        if (
            name in result
            or path.is_absolute()
            or ".." in path.parts
            or len(bytes.fromhex(digest)) != 32
        ):
            raise ValueError("Invalid input manifest entry: " + name)
        result[name] = digest
    return result


def urls(name):
    if name.startswith("downloads/"):
        _, feed, file = name.split("/")
        directory = TARGET + "packages/" if feed == "target" else PACKAGES + feed + "/"
        return [MIRROR + directory + file]
    if name.startswith("openwrt-sdk-"):
        return [MIRROR + TARGET + name]
    return ["https://sources.openwrt.org/" + name, "https://downloads.openwrt.org/sources/" + name]


def fetch(url, path):
    subprocess.run(
        [
            "curl",
            "--fail",
            "--location",
            "--proto",
            "=https",
            "--retry",
            "2",
            "--connect-timeout",
            "12",
            "--max-time",
            "600",
            "-o",
            path,
            url,
        ],
        check=True,
    )


def check(path, digest):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if path.is_symlink() or actual != digest:
            raise ValueError(
                f"Unexpected input {path}: expected {digest}, found {actual}, symlink={path.is_symlink()}"
            )


def prepare():
    WORK.mkdir(parents=True, exist_ok=True)
    if not (HERE / "openwrt").exists():
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            tmp = Path(folder)
            fetch(
                "https://codeload.github.com/openwrt/openwrt/tar.gz/" + upstream.COMMIT, tmp / "src"
            )
            with tarfile.open(tmp / "src") as tar:
                tar.extractall(tmp / "unpack", filter="data")
            tree = tmp / "unpack" / ("openwrt-" + upstream.COMMIT)
            if upstream.tree_hash(tree).hex() != upstream.TREE:
                raise ValueError("Unexpected upstream tree")
            tree.rename(HERE / "openwrt")
    # .vscode is ignored by the extracted OpenWrt .gitignore on a fresh checkout.
    settings = HERE / "openwrt/.vscode/settings.json"
    if not settings.exists():
        settings.parent.mkdir(exist_ok=True)
        with settings.open("xb") as out:
            out.write((HERE / "upstream-settings.json").read_bytes())
    upstream.verify()
    for name, digest in entries().items():
        path = WORK / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=WORK) as folder:
                temp = Path(folder) / "input"
                for url in urls(name):
                    try:
                        fetch(url, temp)
                    except subprocess.CalledProcessError:
                        continue
                    check(temp, digest)
                    temp.rename(path)
                    break
                else:
                    raise FileNotFoundError(
                        "Snapshot expired? Restore pinned input from local kit: " + name
                    )
        check(path, digest)
    print(f"PASS: {len(entries())} pinned inputs")


if __name__ == "__main__":
    prepare()
