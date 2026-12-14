#!/usr/bin/env bash
# Host parser only. No host /dev, sysfs, udev, serial, networking, user files or USB.
set -euo pipefail
umask 077
pkg=$(realpath -e "$1")
app=$(realpath -e "$2")
test -f "$pkg/download_agent/flash.xml"
test -x "$app/SPFlashToolV6"
operation="${3:-firmware-upgrade}"
case "$operation" in firmware-upgrade|download) ;; *) exit 2 ;; esac
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
status=0
/usr/bin/bwrap --unshare-all --die-with-parent --new-session --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc --symlink usr/lib /lib --symlink usr/lib /lib64 --symlink usr/bin /bin \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /work --dir /work/logs \
    --ro-bind "$app" /app --ro-bind "$pkg" /package --chdir /work \
    --setenv HOME /tmp --setenv PATH /usr/bin --setenv LANG C.UTF-8 --setenv LD_LIBRARY_PATH /app \
    --setenv QT_QPA_PLATFORM offscreen /usr/bin/timeout -k 1 3 /usr/bin/stdbuf -oL -eL \
    /app/SPFlashToolV6 -c "$operation" -f /package/download_agent/flash.xml >"$tmp/run" 2>&1 || status=$?
cat "$tmp/run"
test "$status" -eq 124
test "$(grep -c 'XML schema validation passed!' "$tmp/run")" -ge 2
grep -Fq 'scan device START' "$tmp/run"
! grep -Eiq 'connect brom success|enter DA mode|schema validation failed' "$tmp/run" || exit 1
echo "PASS: $operation parser reached device discovery in isolated /dev. No device access."
