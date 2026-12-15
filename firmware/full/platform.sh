# Only staged in the isolated single-slot profile.
REQUIRE_IMAGE_METADATA=1
REQUIRE_IMAGE_SIGNATURE=1
RAMFS_COPY_BIN="rgfull fwtool ucert usign sha256sum jsonfilter ubinfo ubiblock ubiupdatevol ubimkvol ubirmvol ubirsvol"
RAMFS_COPY_DATA="/etc/rg500l/release-keys/* /lib/rg500l/config.sh"

platform_check_image() {
	notify_firmware_test_result rg500l_aonly 1
	[ "$#" = 1 ] && [ "$FWTOOL_SIGNATURE" = 0 ] && [ "$FWTOOL_DEVICE_MATCH" = 0 ] &&
		/sbin/rgfull check "$1" >/dev/null || return 74
}

platform_pre_upgrade() {
	[ "$1" = /tmp/rg500l-full/image.bin ] || exit 1
	. /lib/rg500l/config.sh || exit 1
	case "$(cat /tmp/rg500l-full/mode):$UPGRADE_BACKUP" in
		1:/tmp/sysupgrade.tgz) rg_check_config "$UPGRADE_BACKUP" || exit 1 ;;
		0:) [ ! -e /tmp/sysupgrade.tgz ] || exit 1 ;;
		*) exit 1 ;;
	esac
	/sbin/rgfull check "$1" >/dev/null || exit 1
	echo "RG-FULL preflight complete" >/dev/console || exit 1
}

platform_do_upgrade() {
	[ "$1" = /tmp/rg500l-full/image.bin ] || exit 1
	exec /sbin/rgfull write "$1"
	exit 1
}
