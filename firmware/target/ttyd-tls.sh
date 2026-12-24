#!/bin/sh
# libwebsockets reads PEM. Keep format conversions in a root-only tmpfs directory.
set -eu
umask 077
dir=/var/run/rg500l-ttyd
case "${1-}" in
	clear)
		[ -d "$dir" ] || exit 0
		rm -f "$dir/cert.pem" "$dir/key.pem"
		rmdir "$dir"
		exit ;;
	prepare) ;;
	*) exit 2 ;;
esac
[ ! -s "$dir/cert.pem" ] || [ ! -s "$dir/key.pem" ] || exit 0
mkdir -p -m 700 "$dir"
tmp=$(mktemp -d "$dir/.new.XXXXXXXX")
trap 'rm -f "$tmp/cert" "$tmp/key"; rmdir "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
openssl x509 -in /etc/uhttpd.crt -out "$tmp/cert"
openssl pkey -in /etc/uhttpd.key -passin pass: -out "$tmp/key"
mv -f "$tmp/key" "$dir/key.pem"
mv -f "$tmp/cert" "$dir/cert.pem"
