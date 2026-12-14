#!/bin/sh
# Only run in scripts/smoke.sh's networkless QEMU sandbox.
[ -f /image/etc/rg500l-build ] && [ -x /tmp/bin/jshn ] || exit 1
. /lib/functions.sh
. /lib/functions/network.sh
. /lib/netifd/netifd-proto.sh
INCLUDE_ONLY=1
. /tmp/ql_datacall.sh
hexdump() { echo '0 0 0 0 0 0000'; }
ubus() {
    if [ "$2" = service ]; then
        echo 'ql_netd ql_ril_service atcid submonitor mtk_netagent'
    elif [ "$3" = notify_proto ]; then
        echo "$4" > /tmp/wan.json
    else
        return 1
    fi
}
ip() { echo '7: ccmni2: <UP,LOWER_UP>'; }
sleep() { :; }
ql_datacall() {
    case "$1" in
        --nw_radio_state_get) echo 2 ;;
        --show_sim_status) echo QL_SIM_STATUS_READY ;;
        --check_nw_status) echo registered ;;
        --data_call_act)
            echo '{"result":0,"cid":1,"ifname":"ccmni2","v4_addr":"192.0.2.2","v4_mask":"30","v4_gw":"192.0.2.1","v4_dns1":"192.0.2.53","v6_addr":"2001:db8::2","v6_gw":"fe80::1","v6_dns1":"2001:db8::53","v6_prefix":"2001:db8:1::","v6_prefix_len":64,"mtu":1400}'
            ;;
    esac
}
echo 000000000000000 >/tmp/imei
uci set system.@system[0].enable_sensitive_log=0
json_load '{"auto_conf":0,"apn":"test","iptype":3,"mtu":1400}'
proto_ql_datacall_setup wan || exit 1
test -s /tmp/wan.json
