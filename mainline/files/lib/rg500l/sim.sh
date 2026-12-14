# Invoked by mipc_wan.init for the factory-generated cellular WAN only.
# A registered SIM can still be waiting for the APN database at first boot.
rg500l_provision() {
    local attempts=0
    while [ "$attempts" -lt 30 ]; do
        [ "$(uci -q get network.wan.device)" = ccmni2 ] || return 0
        [ "$(uci -q get network.wan.proto)" = dhcp ] || return 0
        [ "$(uci -q get network.wan.auto_conf)" != 0 ] || return 0
        [ -z "$(uci -q get network.wan.apn)" ] || return 0
        check_sim "$1"
        [ "$(uci -q get network.wan.proto)" = ql_datacall ] && return 0
        attempts=$((attempts + 1))
        [ "$attempts" -ge 30 ] || sleep 4
    done
    logger -t rg500l-sim 'SIM provisioning timed out, leaving LAN unchanged'
    return 1
}
