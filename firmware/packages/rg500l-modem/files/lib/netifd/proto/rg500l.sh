#!/bin/sh
. /lib/functions.sh
. /lib/netifd/netifd-proto.sh
init_proto "$@"

proto_rg500l_init_config() {
	no_device=1
	available=1
	proto_config_add_string apn
	proto_config_add_int iptype
	proto_config_add_boolean roaming
	proto_config_add_int mtu
	proto_config_add_int auth
	proto_config_add_string username
	proto_config_add_string password
	proto_config_add_defaults
}

proto_rg500l_setup() {
	local interface="$1" apn iptype roaming mtu auth username password defaultroute peerdns metric denied
	json_get_vars apn iptype roaming mtu auth username password defaultroute peerdns metric
	# A single modem, SIM and data context. Refuse duplicate sessions.
	if [ "$interface" != wan ] || [ ! -x /opt/rg500l/vendor/usr/bin/ql_datacall ]; then
		proto_notify_error "$interface" RG_RUNTIME_MISSING
		proto_block_restart "$interface"
		return 1
	fi
	# Keep the guarded session in netifd's normal lifecycle, even if policy
	# currently forbids a data call. It rechecks before every activation.
	denied=$(/usr/libexec/rg500l/quota dial) || proto_notify_error "$interface" "${denied:-RG_POLICY_STATE}"
	# Keep credentials out of the long-lived session argv. proto_export puts
	# them in the child environment; the session unsets them after reading.
	proto_export "RG_AUTH=${auth:-0}"
	proto_export "RG_USERNAME=${username:-}"
	proto_export "RG_PASSWORD=${password:-}"
	proto_run_command "$interface" /usr/libexec/rg500l/session "$interface" "${apn:--}" \
		"${iptype:-3}" "${roaming:-0}" "${mtu:-0}" "${defaultroute:-1}" "${peerdns:-1}" "${metric:-0}"
}

proto_rg500l_teardown() {
	local interface="$1"
	proto_kill_command "$interface"
	# The session normally deactivates on TERM. ERROR is set by netifd
	# when the process has already exited, e.g. after a forced kill.
	[ "$interface" = wan ] && [ -n "$ERROR" ] || return 0
	case "$(cat /tmp/rg500l/wan 2>/dev/null)" in
		connecting|online)
			# A stopped modem already dropped the context; deactivating
			# now could land on the next call.
			[ "$(cat /tmp/rg500l/modem 2>/dev/null)" = ready ] &&
				timeout -s KILL 3 chroot /modemroot /usr/bin/ql_datacall --data_call_deact 1 >/dev/null 2>&1 || :
			echo offline >/tmp/rg500l/wan;;
	esac
}
add_protocol rg500l
