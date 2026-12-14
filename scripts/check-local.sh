#!/usr/bin/env bash
# Rebuild the locally generated kit without the checkout, downloads, network or USB.
set -euo pipefail
cd "$(dirname "$0")/.."
kit=rg500l-mt6890-local-source.tar.gz
if [[ ${1:-} = mainline ]]; then kit=rg500l-mt6890-local-source-mainline.tar.gz; fi
test -f "private/$kit" || { echo 'Run make local-source PACKAGE=... first' >&2; exit 1; }
(cd private && sha256sum -c "$kit.sha256")
mkdir -p work
stage=$(mktemp -d "$PWD/work/offline-XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
bwrap --unshare-all --die-with-parent --new-session --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc \
    --symlink usr/lib /lib --symlink usr/lib /lib64 --symlink usr/bin /bin --symlink usr/bin /sbin \
    --dev /dev --proc /proc --tmpfs /tmp --dir /tmp/home --dir /home --dir /mnt \
    --ro-bind "$PWD/private/$kit" /source.tar.gz --bind "$stage" /project --chdir /project \
    --setenv HOME /tmp/home --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
    --setenv KIT_MODE "${1:-base}" --setenv RG_INPUT /nonexistent --setenv JOBS "${JOBS:-3}" \
    /usr/bin/bash -eu -o pipefail -c '
        tar -xzf /source.tar.gz --strip-components=1
        test -d private/vendor
        test ! -e private/phy13/before
        test ! -e dist
        test ! -e work/compiled
        if [[ $KIT_MODE = mainline ]]; then
            (cd work/upstream && sha256sum --quiet -c ../../mainline/inputs.sha256)
            make mainline
        else
            make
        fi
        set -- dist/*/*_Matched
        test "$#" = 1
        make verify PACKAGE="$1"
        (cd "$(dirname "$1")" && sha256sum -c *.zip.sha256)
        if [[ $KIT_MODE = mainline ]]; then
            make mainline-verify PACKAGE="$(cat work/upstream/release.path)"
        fi
        echo "PASS: offline source kit rebuilt and verified in an empty directory"
    '
