#!/bin/sh
# RG500L-EU A-only configuration handoff. Sourced by the patched
# /sbin/sysupgrade and by /etc/init.d/rg-full-restore. Only fixed local
# source paths are read; no caller supplies a configuration path.
#
# rg_check_config [ARCHIVE]  read-only readiness check; with an archive also
#                            require it to match the live configuration.
# rg_save_config OUT         build and publish the private configuration tar.
# rg_restore_config          validate the extracted stage and restore it.
#
# The tar contains only etc/rg500l-restore/{manifest,config/,identity/}.
# Host key material and the root account hash never leave the device and are
# never printed.

RG_CONFIG_NAMES="dhcp dropbear firewall luci network system wireless"
RG_REQUIRED_NAMES="network firewall system"
RG_IDENTITY_NAMES="dropbear_rsa_host_key dropbear_ecdsa_host_key dropbear_ed25519_host_key authorized_keys root_hash"
RG_HOST_KEYS="dropbear_rsa_host_key dropbear_ecdsa_host_key dropbear_ed25519_host_key"

RG_CONFIG_DIR=/etc/config
RG_DROPBEAR_DIR=/etc/dropbear
RG_SHADOW=/etc/shadow
RG_STAGE=/etc/rg500l-restore
RG_STAGE_CONFIG=$RG_STAGE/config
RG_STAGE_IDENTITY=$RG_STAGE/identity
RG_STAGE_MANIFEST=$RG_STAGE/manifest
RG_FAILED=/etc/rg500l-restore.failed
RG_DONE=/etc/rg500l-restore.done
RG_RUNNING=/etc/rg500l-restore.running

RG_PREINIT_TAR=/sysupgrade.tgz
RG_MANIFEST_HEADER=rg500l-config-v1
RG_MAX_CONFIG=262144
RG_MAX_IDENTITY=65536
RG_MAX_TOTAL=4194304
RG_MAX_MANIFEST=8192
RG_MAX_ARCHIVE=8388608
RG_MODEL=/rom/etc/rg500l/model
RG_MACS=/etc/rg500l/macs
RG_READY=/tmp/rg500l/management-ready
RG_MODEL_MODE=
RG_EXTRA_IDS="authorized_keys root_hash"
if [ -e "$RG_MODEL" ]; then
	RG_MODEL_MODE=$(awk 'NR == 2 {print}' "$RG_MODEL")
	RG_MANIFEST_HEADER=rg500l-config-v2
	RG_EXTRA_IDS="macs root_hash"
	RG_IDENTITY_NAMES="$RG_HOST_KEYS $RG_EXTRA_IDS"
fi

rg_log() {
	echo "RG-FULL $*" >&2
}

rg_in_list() {
	case " $2 " in
	*" $1 "*) return 0 ;;
	esac
	return 1
}

rg_file_ok() {
	[ -f "$1" ] && [ ! -L "$1" ] || return 1
	[ "$(LC_ALL=C ls -ld "$1" 2>/dev/null | LC_ALL=C awk '{print $2}')" = 1 ]
}

rg_dir_ok() {
	[ -d "$1" ] && [ ! -L "$1" ]
}

rg_mode() {
	LC_ALL=C ls -ld "$1" 2>/dev/null | cut -c1-10
}

rg_size() {
	wc -c <"$1" 2>/dev/null | LC_ALL=C awk '{print $1; exit}'
}

rg_sha() {
	sha256sum "$1" 2>/dev/null | LC_ALL=C awk 'NR == 1 {print $1; exit}'
}

rg_number_ok() {
	case "$1" in
	'' | *[!0-9]*) return 1 ;;
	esac
	return 0
}

rg_tools_ok() {
	local tool
	for tool in awk cat chmod chown cmp cut dropbearkey grep head hexdump \
	    ls mkdir mktemp mv rm sha256sum sort sync tar uci wc; do
		command -v "$tool" >/dev/null 2>&1 || return 1
	done
}

rg_uci_clean() {
	local changes
	changes=$(uci changes 2>/dev/null) || return 1
	[ -z "$changes" ]
}

rg_usb_profile_ok() {
	local dir proto device ipaddr input
	dir=$1
	proto=$(uci -q -c "$dir" get network.usb.proto 2>/dev/null) || return 1
	device=$(uci -q -c "$dir" get network.usb.device 2>/dev/null) || return 1
	ipaddr=$(uci -q -c "$dir" get network.usb.ipaddr 2>/dev/null) || return 1
	input=$(uci -q -c "$dir" get firewall.usb.input 2>/dev/null) || return 1
	[ "$proto" = static ] && [ "$device" = usb0 ] &&
		[ "$ipaddr" = 192.168.77.1 ] && [ "$input" = ACCEPT ]
}

rg_restore_root_ready() {
	LC_ALL=C awk '
		$2 == "/rom" && $3 == "squashfs" { rom = 1 }
		$2 == "/overlay" && $3 == "ubifs" { overlay = 1 }
		$2 == "/" && ($3 == "overlay" || $3 == "overlayfs") { root = 1 }
		END { exit !(rom && overlay && root) }
	' /proc/mounts
}

rg_hash_ok() {
	[ -n "$1" ] && [ ${#1} -le 256 ] || return 1
	case "$1" in
	'!' | '*' | 'x' | '!!' | '!*' | '!'*) return 1 ;;
	\$*) ;;
	*) return 1 ;;
	esac
	case "$1" in
	*[!A-Za-z0-9./\$]*) return 1 ;;
	esac
	return 0
}

# Reject NUL, C0/C1 controls, scripts, overlong UTF-8, surrogates and
# truncated sequences. BusyBox has no iconv; hexdump keeps this byte exact.
rg_text_ok() {
	[ "$(head -c 2 "$1" 2>/dev/null)" != '#!' ] || return 1
	hexdump -v -e '16/1 "%02x" "\n"' "$1" 2>/dev/null | LC_ALL=C awk '
	function fail() { ok = 0; exit 1 }
	function hexval(c) { return index("0123456789abcdef", c) - 1 }
	BEGIN { ok = 1; state = 0; first = 0; lo = 128; hi = 191; cp = 0 }
	{
		gsub(/[ \t]/, "", $0)
		if (length($0) % 2) fail()
		for (i = 1; i <= length($0); i += 2) {
			h1 = hexval(substr($0, i, 1))
			h2 = hexval(substr($0, i + 1, 1))
			if (h1 < 0 || h2 < 0) fail()
			b = h1 * 16 + h2
			if (state == 0) {
				if (b < 128) {
					if (b == 9 || b == 10 || b == 13 ||
					    (b >= 32 && b < 127)) continue
					fail()
				} else if (b >= 194 && b <= 223) {
					cp = b - 192; state = 1
					first = 1; lo = 128; hi = 191
				} else if (b >= 224 && b <= 239) {
					cp = b - 224; state = 2
					first = 1; lo = (b == 224 ? 160 : 128)
					hi = (b == 237 ? 159 : 191)
				} else if (b >= 240 && b <= 244) {
					cp = b - 240; state = 3
					first = 1; lo = (b == 240 ? 144 : 128)
					hi = (b == 244 ? 143 : 191)
				} else {
					fail()
				}
			} else {
				if (first) {
					if (b < lo || b > hi) fail()
					first = 0
				} else if (b < 128 || b > 191) {
					fail()
				}
				cp = cp * 64 + (b - 128)
				state--
				if (state == 0) {
					if (cp < 128 || (cp >= 127 && cp <= 159)) fail()
					if (cp >= 55296 && cp <= 57343) fail()
					if (cp > 1114111) fail()
				}
			}
		}
	}
	END { if (ok != 1 || state != 0) exit 1 }
	' || return 1
	return 0
}

rg_tmpfs_ok() {
	[ -d /tmp ] && [ ! -L /tmp ] || return 1
	LC_ALL=C awk '$2 == "/tmp" && $3 == "tmpfs" { found = 1 }
		END { exit !found }' /proc/mounts
}

rg_output_name() {
	local name
	case "$1" in
	/tmp/*) ;;
	*) return 1 ;;
	esac
	name=${1#/tmp/}
	case "$name" in
	'' | */* | .* | *[!A-Za-z0-9._-]*) return 1 ;;
	esac
	return 0
}

# Snapshot whitelisted live/staged config bytes and UCI exports.
rg_config_snapshot() {
	local dir out tmp name path size raw exported uci_sha
	dir=$1
	out=$2
	tmp=$3
	rg_dir_ok /etc && rg_dir_ok "$dir" || return 1
	rg_uci_clean || return 1
	: >"$out" || return 1
	for name in $RG_CONFIG_NAMES; do
		path=$dir/$name
		if [ -L "$path" ]; then
			return 1
		fi
		if [ ! -e "$path" ]; then
			rg_in_list "$name" "$RG_REQUIRED_NAMES" && return 1
			continue
		fi
		rg_file_ok "$path" || return 1
		size=$(rg_size "$path")
		rg_number_ok "$size" || return 1
		[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_CONFIG" ] || return 1
		rg_text_ok "$path" || return 1
		raw=$(rg_sha "$path")
		[ ${#raw} -eq 64 ] || return 1
		exported=$tmp/uci.$name
		uci -q -c "$dir" export "$name" >"$exported" 2>/dev/null || return 1
		[ -s "$exported" ] || return 1
		uci_sha=$(rg_sha "$exported")
		[ ${#uci_sha} -eq 64 ] || return 1
		printf '%s %s %s %s\n' "$name" "$size" "$raw" "$uci_sha" >>"$out" ||
			return 1
	done
	rg_uci_clean || return 1
	rg_usb_profile_ok "$dir" || return 1
	return 0
}

rg_custom_dropbear_path_ok() {
	[ -e "$RG_CONFIG_DIR/dropbear" ] || return 0
	uci -q show dropbear >"$1" 2>/dev/null || return 1
	! grep -q 'keyfile=' "$1"
}

# Identity from the running system: validated host keys, authorized_keys and
# the single root account hash. The hash is staged only in memory/tmpfs.
rg_identity_live_snapshot() {
	local out tmp name path size sha host count hash
	out=$1
	tmp=$2
	rg_dir_ok /etc || return 1
	rg_dir_ok "$RG_DROPBEAR_DIR" || return 1
	rg_custom_dropbear_path_ok "$tmp/dropbear.show" || return 1
	: >"$out" || return 1
	host=0
	for name in $RG_HOST_KEYS; do
		path=$RG_DROPBEAR_DIR/$name
		if [ -L "$path" ]; then
			return 1
		fi
		[ -e "$path" ] || continue
		rg_file_ok "$path" || return 1
		size=$(rg_size "$path")
		rg_number_ok "$size" || return 1
		[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_IDENTITY" ] || return 1
		dropbearkey -y -f "$path" </dev/null >/dev/null 2>&1 || return 1
		sha=$(rg_sha "$path")
		[ ${#sha} -eq 64 ] || return 1
		printf '%s %s %s\n' "$name" "$size" "$sha" >>"$out" || return 1
		host=1
	done
	[ "$host" = 1 ] || return 1
	if [ -e "$RG_MODEL" ]; then
		path=$RG_MACS
		rg_macs_ok "$path" || return 1
		name=macs
	else
		path=$RG_DROPBEAR_DIR/authorized_keys
		rg_file_ok "$path" || return 1
		rg_text_ok "$path" || return 1
		grep -q '[^[:space:]]' "$path" || return 1
		name=authorized_keys
	fi
	size=$(rg_size "$path")
	rg_number_ok "$size" || return 1
	[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_IDENTITY" ] || return 1
	sha=$(rg_sha "$path")
	[ ${#sha} -eq 64 ] || return 1
	printf '%s %s %s\n' "$name" "$size" "$sha" >>"$out" || return 1

	rg_file_ok "$RG_SHADOW" || return 1
	rg_text_ok "$RG_SHADOW" || return 1
	count=$(LC_ALL=C awk -F: '$1 == "root" { n++ } END { print n + 0 }' "$RG_SHADOW")
	[ "$count" = 1 ] || return 1
	hash=$(LC_ALL=C awk -F: '$1 == "root" { print $2; exit }' "$RG_SHADOW")
	rg_hash_ok "$hash" || return 1
	printf '%s\n' "$hash" >"$tmp/root_hash" || return 1
	chmod 600 "$tmp/root_hash" || return 1
	size=$(rg_size "$tmp/root_hash")
	sha=$(rg_sha "$tmp/root_hash")
	[ ${#sha} -eq 64 ] || return 1
	printf 'root_hash %s %s\n' "$size" "$sha" >>"$out" || return 1
	return 0
}

# Identity already staged under the fixed archive tree.
rg_identity_stage_snapshot() {
	local dir out name path size sha host
	dir=$1
	out=$2
	rg_dir_ok "$dir" || return 1
	: >"$out" || return 1
	host=0
	for name in $RG_HOST_KEYS; do
		path=$dir/$name
		if [ -L "$path" ]; then
			return 1
		fi
		[ -e "$path" ] || continue
		rg_file_ok "$path" || return 1
		[ "$(rg_mode "$path")" = "-rw-------" ] || return 1
		size=$(rg_size "$path")
		rg_number_ok "$size" || return 1
		[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_IDENTITY" ] || return 1
		dropbearkey -y -f "$path" </dev/null >/dev/null 2>&1 || return 1
		sha=$(rg_sha "$path")
		[ ${#sha} -eq 64 ] || return 1
		printf '%s %s %s\n' "$name" "$size" "$sha" >>"$out" || return 1
		host=1
	done
	[ "$host" = 1 ] || return 1
	for name in $RG_EXTRA_IDS; do
		path=$dir/$name
		rg_file_ok "$path" || return 1
		[ "$(rg_mode "$path")" = "-rw-------" ] || return 1
		size=$(rg_size "$path")
		rg_number_ok "$size" || return 1
		[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_IDENTITY" ] || return 1
		rg_text_ok "$path" || return 1
		if [ "$name" = macs ]; then
			rg_macs_ok "$path" || return 1
		elif [ "$name" = authorized_keys ]; then
			grep -q '[^[:space:]]' "$path" || return 1
		else
			[ "$(wc -l <"$path" | LC_ALL=C awk '{print $1}')" = 1 ] || return 1
			rg_hash_ok "$(cat "$path")" || return 1
		fi
		sha=$(rg_sha "$path")
		[ ${#sha} -eq 64 ] || return 1
		printf '%s %s %s\n' "$name" "$size" "$sha" >>"$out" || return 1
	done
	return 0
}

rg_write_manifest() {
	local config identity out
	config=$1
	identity=$2
	out=$3
	{
		printf '%s\n' "$RG_MANIFEST_HEADER" || exit 1
		LC_ALL=C awk '{printf "config %s %s %s %s\n", $1, $2, $3, $4}' "$config" || exit 1
		LC_ALL=C awk '{printf "identity %s %s %s\n", $1, $2, $3}' "$identity" || exit 1
	} >"$out"
}

rg_manifest_check() {
	LC_ALL=C awk \
		-v header="$RG_MANIFEST_HEADER" \
		-v cfg="$RG_CONFIG_NAMES" -v req="$RG_REQUIRED_NAMES" \
		-v ids="$RG_IDENTITY_NAMES" -v maxc="$RG_MAX_CONFIG" \
		-v maxi="$RG_MAX_IDENTITY" -v maxt="$RG_MAX_TOTAL" '
	BEGIN {
		nc = split(cfg, c, " "); ni = split(ids, id, " "); nr = split(req, r, " ")
		for (i = 1; i <= nc; i++) cidx[c[i]] = i
		for (i = 1; i <= ni; i++) iidx[id[i]] = i
		for (i = 1; i <= nr; i++) need[r[i]] = 1
		lastc = 0; lasti = 0; total = 0
	}
	NR == 1 {
		if ($0 != header) exit 1
		next
	}
	$1 == "config" && NF == 5 {
		if (!($2 in cidx)) exit 1
		if (cidx[$2] <= lastc) exit 1
		lastc = cidx[$2]
		if ($2 in seen) exit 1
		seen[$2] = 1
		if ($3 !~ /^[0-9]+$/ || $3 + 0 <= 0 || $3 + 0 > maxc) exit 1
		if (length($4) != 64 || $4 !~ /^[0-9a-f]+$/) exit 1
		if (length($5) != 64 || $5 !~ /^[0-9a-f]+$/) exit 1
		total += $3 + 0
		next
	}
	$1 == "identity" && NF == 4 {
		if (!($2 in iidx)) exit 1
		if (iidx[$2] <= lasti) exit 1
		lasti = iidx[$2]
		if ($2 in seen) exit 1
		seen[$2] = 1
		if ($3 !~ /^[0-9]+$/ || $3 + 0 <= 0 || $3 + 0 > maxi) exit 1
		if (length($4) != 64 || $4 !~ /^[0-9a-f]+$/) exit 1
		if ($2 == "authorized_keys" || $2 == "macs") auth = 1
		else if ($2 == "root_hash") root = 1
		else host = 1
		next
	}
	{ exit 1 }
	END {
		if (NR < 2 || total > maxt || !auth || !root || !host) exit 1
		for (name in need) if (!(name in seen)) exit 1
	}
	' "$1"
}

# Validate an already extracted stage. It must be exactly the fixed tree with
# 0700 directories, 0600 files and digests matching the canonical manifest.
rg_verify_stage() {
	local stage tmp size name raw uci_sha path exported sha
	stage=$1
	tmp=$2
	rg_dir_ok "$stage" || return 1
	[ "$(rg_mode "$stage")" = "drwx------" ] || return 1
	rg_dir_ok "$stage/config" || return 1
	rg_dir_ok "$stage/identity" || return 1
	[ "$(rg_mode "$stage/config")" = "drwx------" ] || return 1
	[ "$(rg_mode "$stage/identity")" = "drwx------" ] || return 1
	rg_file_ok "$stage/manifest" || return 1
	[ "$(rg_mode "$stage/manifest")" = "-rw-------" ] || return 1
	size=$(rg_size "$stage/manifest")
	rg_number_ok "$size" || return 1
	[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_MANIFEST" ] || return 1
	rg_text_ok "$stage/manifest" || return 1
	rg_manifest_check "$stage/manifest" || return 1

	ls -A "$stage" | LC_ALL=C sort >"$tmp/stage.top" || return 1
	printf 'config\nidentity\nmanifest\n' | cmp -s - "$tmp/stage.top" || return 1
	LC_ALL=C awk '$1 == "config" { print $2 }' "$stage/manifest" |
		LC_ALL=C sort >"$tmp/stage.config.names" || return 1
	ls -A "$stage/config" | LC_ALL=C sort >"$tmp/stage.config.actual" || return 1
	cmp -s "$tmp/stage.config.names" "$tmp/stage.config.actual" || return 1
	LC_ALL=C awk '$1 == "identity" { print $2 }' "$stage/manifest" |
		LC_ALL=C sort >"$tmp/stage.identity.names" || return 1
	ls -A "$stage/identity" | LC_ALL=C sort >"$tmp/stage.identity.actual" || return 1
	cmp -s "$tmp/stage.identity.names" "$tmp/stage.identity.actual" || return 1

	LC_ALL=C awk '$1 == "config" { print $2, $3, $4, $5 }' "$stage/manifest" \
		>"$tmp/stage.config.list" || return 1
	while read -r name size raw uci_sha; do
		path=$stage/config/$name
		rg_file_ok "$path" || return 1
		[ "$(rg_mode "$path")" = "-rw-------" ] || return 1
		[ "$(rg_size "$path")" = "$size" ] || return 1
		[ "$(rg_sha "$path")" = "$raw" ] || return 1
		rg_text_ok "$path" || return 1
		exported=$tmp/stage.uci.$name
		uci -q -c "$stage/config" export "$name" >"$exported" 2>/dev/null ||
			return 1
		[ -s "$exported" ] || return 1
		[ "$(rg_sha "$exported")" = "$uci_sha" ] || return 1
	done <"$tmp/stage.config.list"
	rg_usb_profile_ok "$stage/config" || return 1

	LC_ALL=C awk '$1 == "identity" { print $2, $3, $4 }' "$stage/manifest" \
		>"$tmp/stage.identity.list" || return 1
	while read -r name size sha; do
		path=$stage/identity/$name
		rg_file_ok "$path" || return 1
		[ "$(rg_mode "$path")" = "-rw-------" ] || return 1
		[ "$(rg_size "$path")" = "$size" ] || return 1
		[ "$(rg_sha "$path")" = "$sha" ] || return 1
		case "$name" in
		macs)
			rg_macs_ok "$path" || return 1
			;;
		authorized_keys)
			rg_text_ok "$path" || return 1
			grep -q '[^[:space:]]' "$path" || return 1
			;;
		root_hash)
			rg_text_ok "$path" || return 1
			[ "$(wc -l <"$path" | LC_ALL=C awk '{print $1}')" = 1 ] ||
				return 1
			rg_hash_ok "$(cat "$path")" || return 1
			;;
		*)
			dropbearkey -y -f "$path" </dev/null >/dev/null 2>&1 || return 1
			;;
		esac
	done <"$tmp/stage.identity.list"
	rg_uci_clean || return 1
	return 0
}

# List and type-check a configuration archive, then extract it below dest.
rg_archive_extract() {
	local archive dest size
	archive=$1
	dest=$2
	rg_file_ok "$archive" || return 1
	[ "$(rg_mode "$archive")" = "-rw-------" ] || return 1
	size=$(rg_size "$archive")
	rg_number_ok "$size" || return 1
	[ "$size" -gt 0 ] && [ "$size" -le "$RG_MAX_ARCHIVE" ] || return 1
	[ ! -e "$dest" ] || return 1
	mkdir -m 700 "$dest" || return 1
	tar -tzf "$archive" >"$dest.list" 2>/dev/null || return 1
	tar -tvzf "$archive" >"$dest.types" 2>/dev/null || return 1
	[ -s "$dest.list" ] || return 1
	[ "$(wc -l <"$dest.list" | LC_ALL=C awk '{print $1}')" = "$(wc -l <"$dest.types" | LC_ALL=C awk '{print $1}')" ] || return 1
	LC_ALL=C awk 'substr($0, 1, 1) != "-" && substr($0, 1, 1) != "d" { exit 1 }' \
		"$dest.types" || return 1
	if grep -q ' -> ' "$dest.types" || grep -q ' link to ' "$dest.types"; then
		return 1
	fi
	LC_ALL=C awk -v cfg="$RG_CONFIG_NAMES" -v ids="$RG_IDENTITY_NAMES" '
	BEGIN {
		nc = split(cfg, c, " "); ni = split(ids, id, " ")
		e["etc"] = 1
		e["etc/rg500l-restore"] = 1
		e["etc/rg500l-restore/config"] = 1
		e["etc/rg500l-restore/identity"] = 1
		e["etc/rg500l-restore/manifest"] = 1
		for (i = 1; i <= nc; i++) e["etc/rg500l-restore/config/" c[i]] = 1
		for (i = 1; i <= ni; i++) e["etc/rg500l-restore/identity/" id[i]] = 1
	}
	{
		name = $0
		sub(/\/$/, "", name)
		if (name == "" || name ~ /^\// || name ~ /\.\./ || name ~ /\/\//)
			exit 1
		if (!(name in e) || seen[name]++) exit 1
		seen[name] = 1
	}
	END {
		if (!("etc/rg500l-restore/manifest" in seen)) exit 1
	}
	' "$dest.list" || return 1
	tar -xzf "$archive" -C "$dest" 2>/dev/null || return 1
	return 0
}

# Validate one archive and require it to equal the live configuration.
rg_check_archive() {
	local archive tmp
	archive=$1
	tmp=$2
	rg_archive_extract "$archive" "$tmp/archive" || return 1
	rg_verify_stage "$tmp/archive/etc/rg500l-restore" "$tmp" || return 1
	rg_config_snapshot "$tmp/archive/etc/rg500l-restore/config" \
		"$tmp/archive.config" "$tmp" || return 1
	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/live.config" "$tmp" || return 1
	cmp -s "$tmp/live.config" "$tmp/archive.config" || return 1
	rg_identity_stage_snapshot "$tmp/archive/etc/rg500l-restore/identity" \
		"$tmp/archive.identity" || return 1
	rg_identity_live_snapshot "$tmp/live.identity" "$tmp" || return 1
	cmp -s "$tmp/live.identity" "$tmp/archive.identity" || return 1
	return 0
}

rg_check_config() (
	local archive tmp
	umask 077
	archive=${1:-}
	tmp=
	trap '[ -z "$tmp" ] || rm -rf "$tmp"' EXIT HUP INT TERM
	rg_tools_ok && rg_tmpfs_ok || {
		rg_log "config check failed"
		exit 1
	}
	tmp=$(mktemp -d /tmp/rg500l-check.XXXXXX) || {
		rg_log "config check failed"
		exit 1
	}
	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/live.config" "$tmp" || {
		rg_log "config check failed"
		exit 1
	}
	rg_identity_live_snapshot "$tmp/live.identity" "$tmp" || {
		rg_log "config check failed"
		exit 1
	}
	if [ -n "$archive" ]; then
		rg_output_name "$archive" || {
			rg_log "config check failed"
			exit 1
		}
		rg_check_archive "$archive" "$tmp" || {
			rg_log "config check failed"
			exit 1
		}
	fi
	rg_log "config check passed"
	exit 0
)

rg_save_config() (
	local out tmp pkg name size raw uci_sha sha hash dst src published
	umask 077
	out=${1:-}
	tmp=
	published=0
	trap '[ -z "$tmp" ] || rm -rf "$tmp"; if [ "$published" != 1 ] && [ -n "$out" ] && rg_output_name "$out"; then rm -f "$out"; fi' EXIT HUP INT TERM
	rg_tools_ok && rg_tmpfs_ok && rg_output_name "$out" || {
		rg_log "config save failed"
		exit 1
	}
	tmp=$(mktemp -d /tmp/rg500l-save.XXXXXX) || {
		rg_log "config save failed"
		exit 1
	}
	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/live.config" "$tmp" || {
		rg_log "config save failed"
		exit 1
	}
	rg_identity_live_snapshot "$tmp/live.identity" "$tmp" || {
		rg_log "config save failed"
		exit 1
	}

	pkg=$tmp/pkg
	mkdir -p "$pkg/etc/rg500l-restore/config" "$pkg/etc/rg500l-restore/identity" ||
		{
			rg_log "config save failed"
			exit 1
		}
	chmod 755 "$pkg/etc" || exit 1
	chmod 700 "$pkg/etc/rg500l-restore" "$pkg/etc/rg500l-restore/config" \
		"$pkg/etc/rg500l-restore/identity" || exit 1

	while read -r name size raw uci_sha; do
		src=$RG_CONFIG_DIR/$name
		dst=$pkg/etc/rg500l-restore/config/$name
		cat "$src" >"$dst" || exit 1
		chmod 600 "$dst" || exit 1
		[ "$(rg_size "$dst")" = "$size" ] || exit 1
		[ "$(rg_sha "$dst")" = "$raw" ] || exit 1
	done <"$tmp/live.config"
	while read -r name size sha; do
		dst=$pkg/etc/rg500l-restore/identity/$name
		if [ "$name" = root_hash ]; then
			hash=$(LC_ALL=C awk -F: '$1 == "root" { print $2; exit }' \
				"$RG_SHADOW") || exit 1
			rg_hash_ok "$hash" || exit 1
			printf '%s\n' "$hash" >"$dst" || exit 1
		elif [ "$name" = macs ]; then
			cat "$RG_MACS" >"$dst" || exit 1
		else
			cat "$RG_DROPBEAR_DIR/$name" >"$dst" || exit 1
		fi
		chmod 600 "$dst" || exit 1
		[ "$(rg_size "$dst")" = "$size" ] || exit 1
		[ "$(rg_sha "$dst")" = "$sha" ] || exit 1
	done <"$tmp/live.identity"

	rg_write_manifest "$tmp/live.config" "$tmp/live.identity" \
		"$pkg/etc/rg500l-restore/manifest" || exit 1
	chmod 600 "$pkg/etc/rg500l-restore/manifest" || exit 1

	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/live.config.after" "$tmp" ||
		exit 1
	cmp -s "$tmp/live.config" "$tmp/live.config.after" || exit 1
	rg_identity_live_snapshot "$tmp/live.identity.after" "$tmp" || exit 1
	cmp -s "$tmp/live.identity" "$tmp/live.identity.after" || exit 1

	tar -czf "$tmp/package.tgz" -C "$pkg" etc 2>/dev/null || exit 1
	chmod 600 "$tmp/package.tgz" || exit 1
	rg_archive_extract "$tmp/package.tgz" "$tmp/check" || exit 1
	rg_verify_stage "$tmp/check/etc/rg500l-restore" "$tmp" || exit 1
	rg_config_snapshot "$tmp/check/etc/rg500l-restore/config" \
		"$tmp/check.config" "$tmp" || exit 1
	cmp -s "$tmp/live.config" "$tmp/check.config" || exit 1
	rg_identity_stage_snapshot "$tmp/check/etc/rg500l-restore/identity" \
		"$tmp/check.identity" || exit 1
	cmp -s "$tmp/live.identity" "$tmp/check.identity" || exit 1

	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/live.config.final" "$tmp" ||
		exit 1
	cmp -s "$tmp/live.config" "$tmp/live.config.final" || exit 1
	rg_identity_live_snapshot "$tmp/live.identity.final" "$tmp" || exit 1
	cmp -s "$tmp/live.identity" "$tmp/live.identity.final" || exit 1

	mv -f "$tmp/package.tgz" "$out" || exit 1
	chmod 600 "$out" || exit 1
	if ! sync; then
		rm -f "$out"
		rg_log "config save failed"
		exit 1
	fi
	rg_check_config "$out" || {
		rm -f "$out"
		rg_log "config save failed"
		exit 1
	}
	published=1
	rg_log "config saved"
	exit 0
)

rg_restore_fail() {
	[ "${rg_running_created:-0}" = 1 ] && rm -f "$RG_RUNNING"
	rm -f "$RG_DONE"
	(
		umask 077
		set -C
		printf '%s\n' 'RG-FULL restore failed' >"$RG_FAILED"
	) 2>/dev/null || true
	chmod 600 "$RG_FAILED" 2>/dev/null || true
	sync 2>/dev/null || true
	rg_log "restore failed"
	return 1
}

rg_restore_apply_config() {
	local name size raw uci_sha src dst work
	while read -r name size raw uci_sha; do
		src=$RG_STAGE_CONFIG/$name
		dst=$RG_CONFIG_DIR/$name
		work=$RG_CONFIG_DIR/.rg-full-$name.tmp
		rg_file_ok "$src" && [ "$(rg_mode "$src")" = "-rw-------" ] ||
			return 1
		rm -f "$work"
		(
			umask 077
			set -C
			cat "$src" >"$work"
		) || return 1
		chmod 600 "$work" || return 1
		chown 0:0 "$work" || return 1
		[ "$(rg_size "$work")" = "$size" ] || return 1
		[ "$(rg_sha "$work")" = "$raw" ] || return 1
		sync || return 1
		mv -f "$work" "$dst" || return 1
	done <"$1"
	return 0
}

rg_restore_apply_identity() {
	local name size sha hash hashfile work src dst
	while read -r name size sha; do
		if [ "$name" = macs ]; then
			rg_install_macs "$RG_STAGE_IDENTITY/macs" || return 1
		elif [ "$RG_MODEL_MODE" = migrate ] &&
		     { [ "$name" = authorized_keys ] || [ "$name" = root_hash ]; }; then
			continue
		elif [ "$name" = root_hash ]; then
			rg_file_ok "$RG_SHADOW" || return 1
			hashfile=$RG_STAGE_IDENTITY/root_hash
			rg_file_ok "$hashfile" &&
				[ "$(rg_mode "$hashfile")" = "-rw-------" ] || return 1
			hash=$(cat "$hashfile") || return 1
			rg_hash_ok "$hash" || return 1
			unset hash
			work=/etc/.rg-full-shadow.tmp
			rm -f "$work"
			(
				umask 077
				set -C
				LC_ALL=C awk -F: -v hashfile="$hashfile" '
					BEGIN {
						OFS = ":"
						if ((getline h < hashfile) <= 0) exit 1
						close(hashfile)
						if (h == "") exit 1
						found = 0
					}
					$1 == "root" { $2 = h; found++ }
					{ print }
					END { exit found == 1 ? 0 : 1 }
				' "$RG_SHADOW" >"$work"
			) || return 1
			chmod 600 "$work" || return 1
			chown 0:0 "$work" || return 1
			[ "$(LC_ALL=C awk -F: '$1 == "root" { n++ } END { print n + 0 }' \
				"$work")" = 1 ] || return 1
			sync || return 1
			mv -f "$work" "$RG_SHADOW" || return 1
		else
			rg_dir_ok "$RG_DROPBEAR_DIR" || mkdir -m 700 "$RG_DROPBEAR_DIR" ||
				return 1
			src=$RG_STAGE_IDENTITY/$name
			dst=$RG_DROPBEAR_DIR/$name
			work=$RG_DROPBEAR_DIR/.rg-full-$name.tmp
			rg_file_ok "$src" && [ "$(rg_mode "$src")" = "-rw-------" ] ||
				return 1
			rm -f "$work"
			(
				umask 077
				set -C
				cat "$src" >"$work"
			) || return 1
			chmod 600 "$work" || return 1
			chown 0:0 "$work" || return 1
			[ "$(rg_size "$work")" = "$size" ] || return 1
			[ "$(rg_sha "$work")" = "$sha" ] || return 1
			sync || return 1
			mv -f "$work" "$dst" || return 1
		fi
	done <"$1"
	return 0
}

# One record, in eth0 eth1 usb0 host order. Accept factory unicast
# addresses on migration, generate locally administered addresses only.
rg_macs_ok() {
	rg_file_ok "$1" && [ "$(rg_size "$1")" = 72 ] &&
	LC_ALL=C awk '
		NR != 1 || NF != 4 {exit 1}
		{
			for (i=1; i<=4; ++i) {
				m=tolower($i)
				if (length(m)!=17 || m=="00:00:00:00:00:00" ||
				    m !~ /^[0-9a-f][02468ace]:/ || seen[m]++) exit 1
				if (split(m,a,":")!=6) exit 1
				for (j=1; j<=6; ++j)
					if (a[j] !~ /^[0-9a-f][0-9a-f]$/) exit 1
			}
		}
		END {if (NR!=1) exit 1}
	' "$1"
}

rg_install_macs() {
	local work
	rg_macs_ok "$1" && rg_dir_ok /etc/rg500l || return 1
	work=$(mktemp /etc/rg500l/.macs.XXXXXX) || return 1
	cat "$1" >"$work" && chmod 600 "$work" &&
		cmp -s "$1" "$work" && mv -f "$work" "$RG_MACS" &&
		cmp -s "$1" "$RG_MACS"
}

rg_model_addresses() {
	local tmp="$1" p addr value eth0 eth1 usb host
	if [ ! -e "$RG_MACS" ]; then
		[ ! -L "$RG_MACS" ] && [ ! -e "$RG_DONE" ] || return 1
		for p in eth0 eth1 usb0 host; do
			if [ "$RG_MODEL_MODE" = migrate ]; then
				addr=$(cat "/rom/etc/rg500l/$p") || return 1
			else
				addr=$(hexdump -v -n 5 -e '1/1 ":%02x"' /dev/urandom) || return 1
				addr=02$addr
			fi
			printf '%s\n' "$addr" >>"$tmp/addresses" || return 1
		done
		awk 'NR == 1 {printf "%s",$0; next} {printf " %s",$0} END {print ""}' \
			"$tmp/addresses" >"$tmp/macs" && rg_install_macs "$tmp/macs" || return 1
	fi
	rg_macs_ok "$RG_MACS" && read -r eth0 eth1 usb host <"$RG_MACS" || return 1
	for p in eth0 eth1; do
		# A restored explicit override takes precedence over the device default.
		if uci -q get "network.$p.macaddr" >/dev/null; then continue; fi
		value=$eth0
		[ "$p" = eth0 ] || value=$eth1
		uci set "network.$p=device" && uci set "network.$p.name=$p" &&
			uci set "network.$p.macaddr=$value" || return 1
	done
	uci commit network
}

rg_model_policy() {
	local link=usb dev=usb0 tmp="$1"
	if [ -f /rom/etc/rg500l/simulated ]; then
		[ "$(cat /rom/etc/rg500l/simulated)" = 1 ] &&
			[ "$(cat /tmp/sysinfo/board_name)" = linux,dummy-virt ] &&
			[ "$(tr -d '\000' </proc/device-tree/model)" = linux,dummy-virt ] || return 1
		link=lan
		dev=$(uci -q get network.lan.device) || return 1
		case "$dev" in eth0|br-lan) ;; *) return 1 ;; esac
	fi
	rg_usb_profile_ok "$RG_CONFIG_DIR" && rg_model_addresses "$tmp" || return 1
	rm -f "$RG_DROPBEAR_DIR/authorized_keys" /root/.ssh/authorized_keys || return 1
	cat >"$tmp/dropbear" <<EOF || return 1
config dropbear
	option DirectInterface '$link'
	option Port '22'
	option PasswordAuth 'on'
	option RootPasswordAuth 'on'
	option RootLogin 'on'
EOF
	if ! cmp -s "$tmp/dropbear" "$RG_CONFIG_DIR/dropbear"; then
		cat "$tmp/dropbear" >"$RG_CONFIG_DIR/.rg-dropbear" &&
			mv -f "$RG_CONFIG_DIR/.rg-dropbear" "$RG_CONFIG_DIR/dropbear" || return 1
	fi
	uci -q export dropbear >/dev/null && rg_uci_clean || return 1
	# An independent input hook survives fw4 reloads. Check ingress even
	# for packets addressed to the USB IP, without filtering forwarding.
	nft -f - <<EOF
table inet rg_management {
	chain input {
		type filter hook input priority -10; policy accept;
		iifname "lo" accept
		iifname != "$dev" tcp dport { 22, 80, 443 } drop
	}
}
EOF
}

# Model preinit leaves the archive intact. Never let generic sysupgrade
# extraction overlay files before the complete whitelist check.
rg_model_prepare() {
	local tmp="$1" path
	rg_restore_root_ready && rg_tmpfs_ok && rg_tools_ok && rg_uci_clean || return 1
	cmp -s "$RG_MODEL" /etc/rg500l/model || return 1
	case "$RG_MODEL_MODE" in generic|migrate) ;; *) return 1 ;; esac
	for path in "$RG_FAILED" "$RG_RUNNING" "$RG_STAGE" /.sysupgrade.tgz.rgfull /tmp/sysupgrade.tar; do
		[ ! -e "$path" ] && [ ! -L "$path" ] || return 1
	done
	[ ! -L "$RG_PREINIT_TAR" ] && [ ! -L "$RG_DONE" ] || return 1
	if [ ! -e "$RG_PREINIT_TAR" ]; then
		[ "$RG_MODEL_MODE" != migrate ] || [ -f "$RG_DONE" ] || return 1
		if [ -e "$RG_DONE" ]; then
			printf '%s\n' 'RG-FULL restore ok' | cmp -s - "$RG_DONE" || return 1
		fi
		rg_model_policy "$tmp" && sync || return 1
		return 0
	fi
	[ ! -e "$RG_DONE" ] && [ ! -e "$RG_MACS" ] && [ ! -L "$RG_MACS" ] || return 1
	if [ "$RG_MODEL_MODE" = migrate ]; then
		RG_MANIFEST_HEADER=rg500l-config-v1
		RG_IDENTITY_NAMES="$RG_HOST_KEYS authorized_keys root_hash"
		cmp -s /rom/etc/shadow "$RG_SHADOW" || return 1
	fi
	rg_archive_extract "$RG_PREINIT_TAR" "$tmp/input" || return 1
	RG_STAGE=$tmp/input/etc/rg500l-restore
	RG_STAGE_CONFIG=$RG_STAGE/config
	RG_STAGE_IDENTITY=$RG_STAGE/identity
	RG_STAGE_MANIFEST=$RG_STAGE/manifest
}

rg_restore_matches() {
	if [ "$RG_MODEL_MODE" = migrate ]; then
		awk '$1 != "authorized_keys" && $1 != "root_hash"' "$1/apply.identity" >"$1/old.hosts" &&
		awk '$1 != "macs" && $1 != "root_hash"' "$1/after.identity" >"$1/new.hosts" &&
		cmp -s "$1/old.hosts" "$1/new.hosts" && cmp -s /rom/etc/shadow "$RG_SHADOW"
	else
		cmp -s "$1/after.identity" "$1/apply.identity"
	fi
}

rg_restore_config() (
	local tmp
	umask 077
	tmp=
	rg_running_created=0
	trap '[ -z "$tmp" ] || rm -rf "$tmp"' EXIT HUP INT TERM
	if [ -e "$RG_MODEL" ]; then
		tmp=$(mktemp -d /tmp/rg500l-restore.XXXXXX) &&
			rg_model_prepare "$tmp" || { rg_restore_fail; exit 1; }
		[ -e "$RG_PREINIT_TAR" ] || exit 0
	fi
	if [ -e "$RG_FAILED" ]; then
		rg_log "restore blocked"
		exit 1
	fi
	if [ -e "$RG_DONE" ]; then
		[ ! -e "$RG_STAGE" ] || rm -rf "$RG_STAGE"
		rg_log "restore already complete"
		exit 0
	fi
	if [ ! -e "$RG_STAGE" ]; then
		if [ -e "$RG_PREINIT_TAR" ] && [ ! -e "$RG_DONE" ]; then
			rg_restore_fail
			exit 1
		fi
		exit 0
	fi
	rg_tools_ok || {
		rg_restore_fail
		exit 1
	}
	rg_tmpfs_ok || {
		rg_restore_fail
		exit 1
	}
	rg_restore_root_ready || {
		rg_restore_fail
		exit 1
	}
	if [ -e "$RG_RUNNING" ]; then
		rg_restore_fail
		exit 1
	fi
	(
		umask 077
		set -C
		: >"$RG_RUNNING"
	) 2>/dev/null || {
		rg_restore_fail
		exit 1
	}
	rg_running_created=1
	[ -n "$tmp" ] || tmp=$(mktemp -d /tmp/rg500l-restore.XXXXXX) || {
		rg_restore_fail
		exit 1
	}
	rg_dir_ok /etc || {
		rg_restore_fail
		exit 1
	}
	rg_verify_stage "$RG_STAGE" "$tmp" || {
		rg_restore_fail
		exit 1
	}
	rg_dir_ok "$RG_CONFIG_DIR" || {
		rg_restore_fail
		exit 1
	}
	LC_ALL=C awk '$1 == "config" { print $2, $3, $4, $5 }' \
		"$RG_STAGE_MANIFEST" >"$tmp/apply.config" || {
		rg_restore_fail
		exit 1
	}
	LC_ALL=C awk '$1 == "identity" { print $2, $3, $4 }' \
		"$RG_STAGE_MANIFEST" >"$tmp/apply.identity" || {
		rg_restore_fail
		exit 1
	}
	rg_restore_apply_config "$tmp/apply.config" || {
		rg_restore_fail
		exit 1
	}
	rg_restore_apply_identity "$tmp/apply.identity" || {
		rg_restore_fail
		exit 1
	}
	sync || {
		rg_restore_fail
		exit 1
	}

	rg_config_snapshot "$RG_CONFIG_DIR" "$tmp/after.config" "$tmp" || {
		rg_restore_fail
		exit 1
	}
	cmp -s "$tmp/after.config" "$tmp/apply.config" || {
		rg_restore_fail
		exit 1
	}
	if [ "$RG_MODEL_MODE" = migrate ]; then
		rg_model_addresses "$tmp" || { rg_restore_fail; exit 1; }
	fi
	rg_identity_live_snapshot "$tmp/after.identity" "$tmp" || {
		rg_restore_fail
		exit 1
	}
	rg_restore_matches "$tmp" || {
		rg_restore_fail
		exit 1
	}
	rg_uci_clean || {
		rg_restore_fail
		exit 1
	}

	if [ -e "$RG_MODEL" ]; then
		rg_model_policy "$tmp" && sync && rm -f "$RG_PREINIT_TAR" ||
			{ rg_restore_fail; exit 1; }
	fi
	rm -rf "$RG_STAGE" || {
		rg_restore_fail
		exit 1
	}
	(
		umask 077
		set -C
		printf '%s\n' 'RG-FULL restore ok' >"$RG_DONE"
	) 2>/dev/null || {
		rg_restore_fail
		exit 1
	}
	chmod 600 "$RG_DONE" || true
	rm -f "$RG_RUNNING" || {
		rg_restore_fail
		exit 1
	}
	sync || {
		rg_restore_fail
		exit 1
	}
	rg_log "restore complete"
	exit 0
)
