"""Make the complete text layer editable locally; never add vendor dumps to a source kit."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from . import ROOT, phy13_root
from .rootfs import PLATFORM, require
from .userspace import PROGRAMS

# Template edits in the public tree must stay authoritative. Other scripts,
# configs and web resources live in a private per-device working copy.
PLATFORM_DIR = PLATFORM.relative_to(ROOT)
BINARY = set(PROGRAMS.values())


def file_kind(data):
    if data.startswith(b"\x7fELF"):
        return "elf"
    if b"\0" in data:
        return "data"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "data"
    return "script" if data.startswith(b"#!") else "text"


def platform_files():
    return {p.relative_to(PLATFORM).as_posix() for p in PLATFORM.rglob("*") if p.is_file()}


def inventory(root, output, *, matched=False):
    """Record every inode, including links, without following guest absolute links."""
    output.mkdir(parents=True, exist_ok=True)
    owners = defaultdict(list)
    packages = []
    opkg = root/"usr/lib/opkg/info"
    for control in sorted(opkg.glob("*.control")):
        fields = dict(re.findall(r"^([\w-]+): (.*)$", control.read_text(), re.M))
        name = fields["Package"]
        src = fields.get("Source", "")
        if "/feeds/" in src:
            src = "feeds/" + src.split("/feeds/", 1)[1]
        if src.startswith("/"):
            src = ""
        recipe = ""
        if src.startswith("feeds/base/") and ".." not in Path(src).parts:
            candidate = Path("openwrt/package")/src.removeprefix("feeds/base/")/"Makefile"
            if (ROOT/candidate).is_file():
                recipe = candidate.as_posix()
        packages.append((name, fields["Version"], fields.get("License", ""), src, recipe))
        listing = control.with_suffix(".list")
        if listing.is_file():
            for item in listing.read_text().splitlines():
                owners[item.lstrip("/")].append(name)
    with (output/"packages.tsv").open("w", newline="") as fp:
        writer = csv.writer(fp, delimiter="\t", lineterminator="\n")
        writer.writerow(["package", "version", "declared_license", "original_source", "related_recipe"])
        writer.writerows(packages)
    platform = platform_files()
    stats = Counter()
    with (output/"files.tsv").open("w", newline="") as fp:
        writer = csv.writer(fp, delimiter="\t", lineterminator="\n")
        writer.writerow(["path", "kind", "mode", "sha256", "provider", "opkg_owner"])
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                data, kind = os.fsencode(path.readlink()), "symlink"
            elif path.is_dir():
                data, kind = None, "directory"
            else:
                require(path.is_file(), "special file in root: "+rel)
                data = path.read_bytes()
                kind = file_kind(data)
            provider = "Backup"
            if rel in platform:
                provider = str(PLATFORM_DIR/rel)
            elif rel in BINARY:
                provider = "LG6851F + OpenWrt 23.05.3 SDK" if matched else "OpenWrt SDK"
            elif matched and (kind == "elf" or rel == "usr/lib/libre.a"):
                provider = "private/mt6890-src/"+rel+" + Backup data"
            elif matched and rel == "etc/init.d/zmtk_boot_done":
                provider = "files/phy13/zmtk_boot_done"
            elif rel == "usr/lib/opkg/status":
                provider = "rg500l.rootfs.prune"
            elif kind in ("script", "text"):
                provider = "private/rootfs/"+rel
            stats[kind] += 1
            writer.writerow([rel, kind, format(path.lstat().st_mode & 0o7777, "04o"),
                             hashlib.sha256(data).hexdigest() if data is not None else "",
                             provider, ",".join(sorted(owners[rel]))])
        writer.writerow(["dev/console", "char 5,1", "0600", "", "mksquashfs", ""])
    stats["packages"] = len(packages)
    (output/"summary.json").write_text(json.dumps(stats, indent=2, sort_keys=True)+"\n")
    return dict(stats)


def editable_files(root, *, matched=False):
    excluded = platform_files() | BINARY | {"usr/lib/opkg/status"}
    if matched:
        excluded.add(phy13_root.DONE)
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel not in excluded and file_kind(p.read_bytes()) in ("text", "script"):
            yield rel, p


def export_text(root, output, *, matched=False):
    """Copy only ordinary text, never links, ELF, user overlays or generated files."""
    require(not output.exists() and not output.is_symlink(), "will not overwrite "+str(output))
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        stage = Path(td)/"files"
        stage.mkdir(mode=0o700)
        count = 0
        for rel, src in editable_files(root, matched=matched):
            target = stage/rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            target.chmod(0o600)
            count += 1
        stage.rename(output)
    print(f"{count} local text files for make custom: {output}")
    return count


def text_inputs(edits):
    """Validate the input tree before opening files, including special inodes."""
    require(edits.is_dir() and not edits.is_symlink(), "run make edit before make custom")
    paths = {}
    for p in edits.rglob("*"):
        require(not p.is_symlink(), "symlink in local text tree: "+str(p))
        if not p.is_dir():
            require(p.is_file(), "unexpected local inode: "+str(p))
            paths[p.relative_to(edits).as_posix()] = p
    return paths


def apply_text(root, edits, *, matched=False):
    """Only replace existing UTF-8 files. Keep guest modes and never follow edit links."""
    paths = text_inputs(edits)
    expected = dict(editable_files(root, matched=matched))
    # Older checkouts exported the Current or Matched confirmation as a text file.
    if matched and phy13_root.DONE in paths:
        old = paths.pop(phy13_root.DONE).read_bytes()
        require(old in ((root/phy13_root.DONE).read_bytes(), phy13_root.TRIAL.read_bytes()),
                "edit files/phy13/zmtk_boot_done in the source tree")
    mismatch = paths.keys() ^ expected.keys()
    require(not mismatch, "missing or unknown local text file: "+str(sorted(mismatch)[:4]))
    changes = {}
    for rel, p in paths.items():
        data = p.read_bytes()
        dest = expected[rel]
        require(file_kind(data) in ("text", "script"), "non-text edit: "+rel)
        if data != dest.read_bytes():
            require(dest.stat().st_nlink == 1, "cannot edit shared inode: "+rel)
            dest.write_bytes(data)
            changes[rel] = hashlib.sha256(data).hexdigest()
    return changes
