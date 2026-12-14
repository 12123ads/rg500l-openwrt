"""Verify the extracted upstream main tree without needing its .git directory."""

import os
import stat
from hashlib import sha1
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMIT = (HERE / "revision").read_text().strip()
TREE = "9e4bc2c2eba5a150ec88f6286e7618a678c71657"
SNAPSHOT = "r39348-b9ebc82043"
VERSION = "r39359-" + COMMIT[:10]


def git_object(kind, data):
    header = f"{kind} {len(data)}\0".encode()
    return sha1(header + data, usedforsecurity=False).digest()


def tree_hash(root):
    entries = {}
    for path in root.iterdir():
        name = os.fsencode(path.name)
        if path.is_symlink():
            mode = b"120000"
            value = git_object("blob", os.fsencode(path.readlink()))
        elif path.is_dir():
            mode = b"40000"
            value = tree_hash(path)
        elif path.is_file():
            mode = b"100755" if path.stat().st_mode & stat.S_IXUSR else b"100644"
            value = git_object("blob", path.read_bytes())
        else:
            raise ValueError(f"Unexpected file type: {path}")
        key = name + (b"/" if mode == b"40000" else b"")
        entries[key] = mode + b" " + name + b"\0" + value
    return git_object("tree", b"".join(entries[k] for k in sorted(entries)))


def verify():
    actual = tree_hash(HERE / "openwrt").hex()
    if actual != TREE:
        raise ValueError(f"OpenWrt tree mismatch: {actual}, expected {TREE}")
    print(f"PASS: {VERSION} upstream Git tree {actual}")


if __name__ == "__main__":
    verify()
