"""Only the SDK, signed APK feeds, kernel and JFFS2 patch used by the RAM boot."""
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
WORK = HERE.parent / "work/upstream"
OPENWRT = "16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451"
SNAPSHOTS = "https://downloads.openwrt.org/snapshots/"
TARGET = SNAPSHOTS + "targets/mediatek/filogic/"


def url(name):
    if name.startswith("linux-"):
        return "https://cdn.kernel.org/pub/linux/kernel/v6.x/" + name
    if name.startswith("openwrt-sdk-"):
        return TARGET + name
    if name == "530-jffs2_make_lzma_available.patch":
        return (f"https://raw.githubusercontent.com/openwrt/openwrt/{OPENWRT}/"
                "target/linux/generic/pending-6.18/" + name)
    if name.startswith("downloads/target/"):
        return TARGET + "packages/" + Path(name).name
    if name.startswith("downloads/base/"):
        return SNAPSHOTS + "packages/aarch64_cortex-a53/base/" + Path(name).name
    raise ValueError("Unknown input: " + name)


def entries():
    result = {}
    for row in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = row.split("  ")
        if (name in result or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not re.fullmatch(r"(?:downloads/(?:base|target)/)?[a-zA-Z0-9_][\w.+~-]*", name)):
            raise ValueError("Invalid input manifest entry: " + name)
        result[name] = digest
    return result


def check(path, digest):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f"Unexpected input {path}: expected {digest}, found {actual}")


def prepare():
    inputs = entries()
    for name, digest in inputs.items():
        path = WORK / name
        if path.exists() or path.is_symlink():
            check(path, digest)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            temp = Path(folder) / "input"
            subprocess.run([
                "curl", "-fLSs", "--proto", "=https", "--retry", "3",
                "--connect-timeout", "15", "--max-time", "600", "-o", temp, url(name),
            ], check=True)
            check(temp, digest)
            temp.rename(path)
    print(f"PASS: {len(inputs)} pinned inputs")


if __name__ == "__main__":
    prepare()
