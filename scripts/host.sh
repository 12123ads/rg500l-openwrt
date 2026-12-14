#!/usr/bin/env bash
# OpenWrt 23.05 performs the distutils check during defconfig as well as SDK setup.
set -euo pipefail
base=$(cd "$(dirname "$0")/.." && pwd)
if ! python3 -c 'import distutils' 2>/dev/null; then
    venv="$base/work/venv"
    if [[ ! -x "$venv/bin/python" ]]; then
        python3 -m venv --system-site-packages "$venv"
    fi
    site=$("$venv/bin/python" -c 'import sysconfig;print(sysconfig.get_path("purelib"))')
    if [[ ! -f "$site/setuptools/_distutils/__init__.py" ]]; then
        "$venv/bin/python" -m pip install --disable-pip-version-check --retries 2 --timeout 15 setuptools==80.10.2
    fi
    mkdir -p "$base/work/compat"
    ln -sfn "$site/setuptools/_distutils" "$base/work/compat/distutils"
    export PYTHONPATH="$base/work/compat:$site:$site/setuptools/_vendor"
    python3 -c 'import distutils'
fi
exec "$@"
