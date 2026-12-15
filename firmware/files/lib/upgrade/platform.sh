# Never fall back to the generic NAND writer, even with a forced sysupgrade.
REQUIRE_IMAGE_METADATA=1
platform_check_image() {
	echo "RG500L-EU trial image. Firmware installation is disabled." >&2
	return 1
}
platform_do_upgrade() { return 1; }
