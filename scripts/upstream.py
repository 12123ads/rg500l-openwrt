"""Recover matching *upstream* userland sources for inspection, without replacing device binaries."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT/"openwrt/target/linux/gem6xxx/profiles/related.tsv"
SOURCES = ROOT/"openwrt/sources"
OUTPUT = ROOT/"private/upstream"
MIRRORS = ("https://sources.openwrt.org/", "https://downloads.openwrt.org/sources/")


def recipe_source(recipe, version):
    """Only consider literal values from local recipes, not commands or feed URLs."""
    fields = dict(re.findall(r"^(PKG_\w+)\s*:=\s*([^\n]+)", recipe.read_text(), re.M))
    name = fields.get("PKG_NAME", "")
    if not re.fullmatch(r"[\w+.-]+", name) or name in ("linux", "toolchain", "linux-firmware"):
        return None
    if "PKG_SOURCE_DATE" in fields:
        tag = fields["PKG_SOURCE_DATE"] + "-" + fields.get("PKG_SOURCE_VERSION", "")[:8]
        filename = f"{name}-{tag}.tar.xz"
        sha = fields.get("PKG_MIRROR_HASH", "")
    else:
        tag = fields.get("PKG_VERSION", "")
        filename = fields.get("PKG_SOURCE", "").replace("$(PKG_NAME)", name).replace("$(PKG_VERSION)", tag)
        sha = fields.get("PKG_HASH", "")
    if not tag or not version.startswith(tag+"-"):
        return None
    if not re.fullmatch(r"[\w+.-]+\.tar\.(?:bz2|xz|gz)", filename) or not re.fullmatch(r"[a-f0-9]{64}", sha):
        return None
    return filename, sha


def index(inventory, output):
    rows = []
    with inventory.open() as fp:
        for p in csv.DictReader(fp, delimiter="\t"):
            recipe = ROOT/p["related_recipe"]
            if not p["related_recipe"] or not recipe.resolve().is_relative_to(ROOT/"openwrt/package"):
                continue
            source = recipe_source(recipe, p["version"])
            if source:
                rows.append([p["package"], p["version"], p["related_recipe"], *source])
    with output.open("w", newline="") as fp:
        writer = csv.writer(fp, delimiter="\t", lineterminator="\n")
        writer.writerow(["package", "installed_version", "recipe", "archive", "sha256"])
        writer.writerows(sorted(rows))
    print(len(rows), "related packages,", len(set(r[3] for r in rows)), "upstream archives")


def digest(archive):
    with archive.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(filename, sha):
    if not re.fullmatch(r"[\w+.-]+\.tar\.(?:bz2|xz|gz)", filename) or not re.fullmatch("[a-f0-9]{64}", sha):
        raise ValueError(filename)
    output = OUTPUT/filename.split(".tar.")[0]
    if output.exists():
        print("kept", output.name, flush=True)
        return True
    cache = ROOT/"work/downloads"
    cache.mkdir(parents=True, exist_ok=True)
    cached = cache/filename
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        if not cached.exists():
            download = Path(temp)/filename
            for mirror in MIRRORS:
                result = subprocess.run(["curl", "--proto", "=https", "-fsSL", "--connect-timeout", "8",
                                         "--max-time", "300", "--speed-time", "25", "--speed-limit", "1024", "-o", download, mirror+filename])
                if result.returncode == 0 and digest(download) == sha:
                    download.replace(cached)
                    break
        if not cached.is_file() or digest(cached) != sha:
            print("missing or wrong hash:", filename, flush=True)
            return False
    with tempfile.TemporaryDirectory(dir=OUTPUT) as td:
        with tarfile.open(cached) as src:
            src.extractall(td, filter="data")
        items = list(Path(td).iterdir())
        if len(items) != 1 or items[0].is_symlink() or not items[0].is_dir():
            raise ValueError("unexpected archive structure: "+filename)
        if not output.exists():
            items[0].rename(output)
        print("verified", output.name, flush=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, help="regenerate catalog from inventory/packages.tsv")
    parser.add_argument("packages", nargs="*", help="optional opkg names")
    args = parser.parse_args()
    if args.index:
        index(args.index, CATALOG)
    else:
        with CATALOG.open() as fp:
            entries = list(csv.DictReader(fp, delimiter="\t"))
        missing = set(args.packages)-{row["package"] for row in entries}
        if missing:
            parser.error("not in catalog: "+", ".join(sorted(missing)))
        (ROOT/"private").mkdir(mode=0o700, exist_ok=True)
        OUTPUT.mkdir(mode=0o700, exist_ok=True)
        archives = {}
        for entry in entries:
            if args.packages and entry["package"] not in args.packages:
                continue
            name = Path(entry["recipe"]).parent.name
            if (SOURCES/("json-c" if name == "libjson-c" else name)).is_dir():
                continue
            archives[entry["archive"]] = entry["sha256"]
        def recover(pair):
            f, sha = pair
            try:
                return None if fetch(f, sha) else f
            except (OSError, ValueError, tarfile.TarError) as exc:
                print("unable to unpack", f, exc, flush=True)
                return f
        with ThreadPoolExecutor(max_workers=5) as pool:
            failures = [f for f in pool.map(recover, sorted(archives.items())) if f]
        print(f"{len(archives)-len(failures)}/{len(archives)} available in {OUTPUT}")
        if failures:
            raise SystemExit("Sources unavailable: "+", ".join(failures))
