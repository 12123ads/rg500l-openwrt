#!/bin/sh
# Run only inside the private, freshly allocated staging directory.
set -eu
test -d overlay && test -f v6.sqfs && test ! -e tree && test ! -e clean.sqfs
umask 022
"$UNPACK" -processors 4 -strict-errors -no-progress -d tree v6.sqfs
test -c tree/dev/console
test -L tree/etc/rc.d/S10rg-full-restore
rm tree/sbin/rgfull tree/etc/init.d/rg-full-restore tree/etc/rc.d/S10rg-full-restore
rm tree/etc/rg500l/release-keys/15f7e51930097683
rmdir tree/etc/rg500l/release-keys
# Preserve directory access for unprivileged services. The private host
# staging directories are mode 0700 and must never replace image directories.
mkdir -m 0755 tree/usr/lib/rg-adb
if [ -f overlay/etc/rg500l/release ]; then
    mkdir -m 0755 tree/usr/lib/rg-ab tree/usr/lib/rg-ab/bin tree/usr/lib/rg-ab/lib
fi
if [ -d overlay/opt/rg500l/vendor ]; then
    mkdir -m 0755 tree/opt/rg500l/vendor/usr/libexec
    find overlay/opt/rg500l/vendor -type l -print | while read -r path; do
        ln -s "$(readlink "$path")" "tree/${path#overlay/}" || exit 1
    done
fi
find overlay -type f -print | while read -r path; do
    dest=tree/${path#overlay/}
    test -d "$(dirname "$dest")" && test ! -L "$dest" || exit 1
    cp -p "$path" "$dest" || exit 1
done
# The inherited v6 view directory was packaged as 0700. Only make the
# static UI traversable, leaving private RPC and credential paths alone.
chmod 0755 tree/www/luci-static/resources/view/rg500l
ln -s ../init.d/rg-identity tree/etc/rc.d/S10rg-identity
if [ -f tree/etc/init.d/rg-ab ]; then
    ln -s ../init.d/rg-ab tree/etc/rc.d/S99rg-ab
elif [ -f tree/etc/init.d/rg-abhealth ]; then
    ln -s ../init.d/rg-abhealth tree/etc/rc.d/S99rg-abhealth
fi
"$PYTHON" -B -m firmware.luci_root resident "$PWD/tree"
"$PACK" tree clean.sqfs -nopad -noappend -root-owned -comp xz -Xpreset 9 -Xe \
    -Xlc 0 -Xlp 2 -Xpb 2 -b 256k -no-xattrs -processors 4 -no-progress
