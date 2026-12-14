#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
. kernel/env.sh
cat <<END
dir /dev 755 0 0
nod /dev/console 600 0 0 c 5 1
dir /sys 755 0 0
dir /proc 755 0 0
dir /tmp 755 0 0
dir /tmp/run 755 0 0
dir /tmp/run/ubus 755 0 0
dir /tmp/sysinfo 755 0 0
dir /tmp/.uci 700 0 0
dir /rom 755 0 0
slink /var /tmp 777 0 0
file /init $out/init 755 0 0
END
python3 - "$out/apks" <<'PY'
from pathlib import Path
import os, sys
system = Path(sys.argv[1])
entries = {}
for directory in (system, Path("kernel/files").absolute()):
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        if name.startswith(("lib/apk", "lib/upgrade", "etc/apk", "etc/uci-defaults")):
            continue
        if name.startswith("lib/modules") or ".ko" in path.suffixes:
            raise ValueError(name)
        entries[name] = path
for name, path in sorted(entries.items()):
    if path.is_symlink():
        print("slink", "/"+name, os.readlink(path), "777 0 0")
    elif path.is_dir():
        print("dir", "/"+name, "755 0 0")
    elif path.is_file():
        print("file", "/"+name, path, "755" if path.stat().st_mode & 0o111 else "644", "0 0")
    else:
        raise ValueError(path)
PY
