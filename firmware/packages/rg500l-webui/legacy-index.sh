#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Only the exact obsolete board redirect is ours to migrate. A fresh build
# gets luci-base's own file; a live A34 gets the same pinned file atomically.
set -eu
index=$1
[ -f "$index" ] && [ ! -L "$index" ] || exit 0
digest=$(sha256sum "$index")
[ "${digest%% *}" = f378c0e7b5364c960cdb075d39bbbb31e1b338e72ca21310ba525005007795d8 ] || exit 0
if [ "$#" -eq 1 ]; then
	rm "$index"
else
	tmp=$(mktemp "${index%/*}/.rg500l-index.XXXXXX")
	trap 'rm -f "$tmp"' EXIT
	cat "$2" > "$tmp"
	chmod 0644 "$tmp"
	mv -f "$tmp" "$index"
fi
