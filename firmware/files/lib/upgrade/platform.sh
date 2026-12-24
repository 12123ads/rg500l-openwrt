# RG500L AB256 uses signed slot-specific boot/root pairs inside sysupgrade tar.
REQUIRE_IMAGE_METADATA=1

rg_sysupgrade_container() {
	local image="$1" prefix='sysupgrade-quectel_rg500l-eu' members control
	[ "$(board_name)" = 'cyber,rg500l-eu-aa' ] || return 1
	fwtool_check_image "$image" || return 1
	members=$(tar -tf "$image" 2>/dev/null) || return 1
	[ "$members" = "$prefix/
$prefix/CONTROL
$prefix/ab256.ota" ] || return 1
	control=$(tar -xOf "$image" "$prefix/CONTROL" 2>/dev/null) || return 1
	[ "$control" = 'BOARD=quectel_rg500l-eu' ]
}

platform_check_image() {
	[ "$#" = 1 ] && rg_sysupgrade_container "$1" &&
		/rom/usr/sbin/rg-ab check-archive "container:$1" && return 0
	# A failed signature/board check is never made writable by --force.
	return 74
}

platform_pre_upgrade() {
	local config='reset'
	[ -z "$UPGRADE_BACKUP" ] || config="$UPGRADE_BACKUP"
	# stage2 invokes this hook before pivoting away from the running root.
	# The manager verifies the signed payload again, writes the inactive slot,
	# switches the boot record only after sync, and reboots on success.
	/rom/usr/sbin/rg-ab apply-archive "container:$1" "$config"
	# Never fall through to a generic NAND writer or retry an incomplete write.
	exit 1
}

platform_do_upgrade() { return 1; }
