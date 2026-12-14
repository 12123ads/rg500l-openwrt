#!/bin/sh
# Copyright :
# Copyright (c) 2023, Quectel Wireless Solutions Co., Ltd. All rights reserved.
# Quectel Wireless Solutions Proprietary and Confidential.

[ -n "$INCLUDE_ONLY" ] || {
. /lib/functions.sh
. /lib/functions/network.sh
. ../netifd-proto.sh
. /usr/share/libubox/jshn.sh
init_proto "$@"
}

proto_ql_datacall_init_config() {
    available=1
    no_device=1
    teardown_on_l3_link_down=1

    proto_config_add_string apn
    proto_config_add_string pincode
    proto_config_add_int auth
    proto_config_add_int mtu
    proto_config_add_string username
    proto_config_add_string password
    proto_config_add_string bearer_bitmask
    proto_config_add_string iabearer_bitmask
    proto_config_add_int roamingtype
    proto_config_add_int iptype
    proto_config_add_string iaapn
    proto_config_add_int iaiptype
    proto_config_add_int iaroamingtype
    proto_config_add_int rattype
    proto_config_add_string plmn
    proto_config_add_int mode
    proto_config_add_int auto_conf
    proto_config_add_int retry
    proto_config_add_int ql_conf
    proto_config_add_int ql_monitor
    proto_config_add_defaults
}

check_auto_apn_prov() {
    echo "Run apn provision by SIM"

    apn_data=`(ql_datacall --apn_provision_by_sim)`
    [ -z "$apn_data" ] && return
    json_load "$apn_data"
    json_get_var db_apn apn
    echo "apn is $db_apn"

    json_get_var db_auth_type auth_type
    json_get_var db_user user
    json_get_var db_password password
    json_get_var db_protocol protocol
    json_get_var db_roaming_protocol roaming_protocol
    json_get_var db_iaapn iaapn
    json_get_var db_iaprotocol iaprotocol
    json_get_var db_mtu mtu
    json_get_var db_plmn plmn

    echo "Config:$1 & SIM:$db_plmn"
    [ "$db_plmn" = $1 ] && return

    uci set network.wan.proto='ql_datacall'
    uci set network.wan.device="ccmni"
    if uci -q get network.wan6 >/dev/null; then uci set network.wan6.device="ccmni"; fi
    uci set network.wan.apn="$db_apn"
    uci set network.wan.auth="$db_auth_type"
    uci set network.wan.username="$db_user"
    uci set network.wan.password="$db_password"
    uci set network.wan.roamingtype="$db_roaming_protocol"
    uci set network.wan.iptype="$db_protocol"
    uci set network.wan.iaapn="$db_iaapn"
    uci set network.wan.iaiptype="$db_iaprotocol"
    uci set network.wan.mtu="$db_mtu"
    uci set network.wan.plmn="$db_plmn"
    uci commit network
    ifup wan

    echo "APN provision done for $2"
    proto_notify_error "$2" APN_CHANGE
    exit 1
}

#ql_data_monitor interface ifname
#monitor data transmission
ql_data_monitor() {
    local interface="$1"
    local ifname="$2"
    local cnt=0

    start_tx_packets=$(cat /sys/class/net/"$ifname"/statistics/tx_packets)
    start_rx_packets=$(cat /sys/class/net/"$ifname"/statistics/rx_packets)

    while true;
    do
        if [ $cnt -eq 60 ] ; then
            end_tx_packets=$(cat /sys/class/net/"$ifname"/statistics/tx_packets)
            end_rx_packets=$(cat /sys/class/net/"$ifname"/statistics/rx_packets)

            during_tx_packets=$(($end_tx_packets-$start_tx_packets))
            during_rx_packets=$(($end_rx_packets-$start_rx_packets))

            echo "$ifname during_tx_packets:$during_tx_packets  during_rx_packets:$during_rx_packets"

            if [ $during_tx_packets -gt 10 ] && [ $during_rx_packets -eq 0 ] ; then
                pdp_reset=$(uci -q get network."$interface".pdp_reset)
                [ -z "$pdp_reset" ] && pdp_reset=0

                reattach=$(uci -q get network."$interface".reattach)
                [ -z "$reattach" ] && reattach=0

                echo "The PDN is failure!!!!"
                if [ $pdp_reset -eq 0 ] ; then
                    echo "Start to reset PDP......"
                    uci set network."$interface".pdp_reset=1
                    uci commit network
                    ifup $interface
                elif [ $reattach -eq 0 ] ; then
                    echo "Start to PS re-attach......"
                    uci set network."$interface".reattach=1
                    uci commit network
                    mipc_wan_cli --at_cmd AT+EGREA=1
                    mipc_wan_cli --at_cmd AT+EGTYPE=0,1
                    mipc_wan_cli --at_cmd AT+EGREA=0
                    mipc_wan_cli --at_cmd AT+EGTYPE=4
                else
                    echo "Start to restart radio......"
                    uci set network."$interface".pdp_reset=0
                    uci set network."$interface".reattach=0
                    uci commit network
                    mipc_wan_cli --at_cmd AT+EFUN=0
                    mipc_wan_cli --at_cmd AT+EFUN=1
                fi
            else
                uci set network."$interface".pdp_reset=0
                uci set network."$interface".reattach=0
                uci commit network
                cnt=0
                start_tx_packets=$end_tx_packets
                start_rx_packets=$end_rx_packets
            fi
        fi

        sleep 1
        let cnt++
    done
}

# This is a reference design by Mediatek
proto_ql_datacall_setup() {
    local interface="$1"
    local sim_state timeout retry imei vlan

    sensitive_log=`uci get system.@system[0].enable_sensitive_log`

    echo "proto_ql_datacall_setup with $interface"

    # Meta mode handling
    bootmode=$(hexdump -v /proc/device-tree/chosen/atag,boot | awk '{print $6}')
    echo  "bootmode:${bootmode}" > /tmp/boot.txt
    if [ ${bootmode} = "0001" ] ;
    then
        proto_notify_error "$interface" META_MODE
        proto_block_restart "$interface"
        return 1
    fi

    # Modem exception handling with retry for 12 * 30 seconds
    modem_try=12
    while [ "$modem_try" -gt 0 ]
    do
        modem_status=$(cat /sys/kernel/ccci/boot | cut -c 5)
        if [ ${modem_status} -eq 5 ] ; then
            let modem_try--
            if [ "$modem_try" -eq 0 ] ; then
                proto_notify_error "$interface" MODEM_EXCEPTION
                proto_block_restart "$interface"
                return 1
            fi
            sleep 30
            echo "Modem exception retry: $modem_try times to left"
        else
            break
        fi
    done

    # Check srv ready
    srv_retry=120
    while [ "$srv_retry" -gt 0 ]
    do
        netd_srv=$(ubus call service list | grep ql_netd)
        if [ -z "$netd_srv" ] ; then
           echo "Wait for ql_netd service ready"
        fi

        ril_srv=$(ubus call service list | grep ql_ril_service)
        if [ -z "$ril_srv" ] ; then
           echo "Wait for ql_ril_service service ready"
        fi

        atcid=$(ubus call service list | grep atcid)
        if [ -z "$atcid" ] ; then
           echo "Wait for atcid ready"
        fi

        submonitor=$(ubus call service list | grep submonitor)
        if [ -z "$submonitor" ] ; then
           echo "Wait for submonitor ready"
        fi

        if [ -n "$netd_srv" ] && [ -n "$ril_srv" ] && [ -n "$atcid" ] ; then
            break;
        fi

        let srv_retry--
        if [ "$srv_retry" -eq 0 ] ; then
            proto_notify_error "$interface" SERVICE_IS_NOT_READY
            proto_block_restart "$interface"
            return 1
        else
            sleep 1
        fi
    done


    # Read from /etc/config/network
    json_get_vars apn auth mtu username password roamingtype iptype iaapn iaiptype iaroamingtype rattype plmn mode auto_conf retry bearer_bitmask iabearer_bitmask ql_conf ql_monitor
    callid=$(echo "$interface" | sed 's/[^0-9]//g')
    [ -z "$callid" ] && callid="1"
    [ -z "$timeout" ] && timeout="5"
    [ -z "$retry" ] && retry="5"
    vlan=$(uci -q get network."$interface".vlan)
    [ -z "$vlan" ] && vlan="0"
    # The IP type is IPv4v6
    [ -z "$roamingtype" ] && roamingtype="3"
    [ -z "$iaroamingtype" ] && iaroamingtype=${roamingtype}
    [ -z "$iptype" ] && iptype="3"
    # NR + LTE only
    [ -z "$rattype" ] && rattype="0"
    # Mode: 1 => Routing 2 => Bridge
    [ -z "$mode" ] && mode="1"
    [ -z "$mtu" ] && mtu="0"
    [ -z "$auto_conf" ] && auto_conf="1"
    [ -z "$plmn" ] && plmn=""
    [ -z "$iaapn" ] && iaapn=${apn}
    [ -z "$iaiptype" ] && iaiptype=${iptype}
    [ -z "$auth" ] && auth="0"
    [ -z "$bearer_bitmask" ] && bearer_bitmask="0xfffdffff"
    [ -z "$iabearer_bitmask" ] && iabearer_bitmask=${bearer_bitmask}


    [ -z "$ql_conf" ] && ql_conf="0"
    [ -z "$ql_monitor" ] && ql_monitor="0"

    # Multiple PDNs
    if [ $callid -gt 1 ] ; then
        auto_conf="0"
    fi

    # Check APN provision from SIM
    if [ "$auto_conf" = "1" ] ; then
        check_auto_apn_prov $plmn $interface
    fi

    # UI configuration issue, no APN
    if [ -z "$apn" ] ; then
        echo "APN is empty"
    fi

    if [ ${mode} -eq 2 ] || [ ${mode} -eq 3 ] ; then
        echo "Bridge mode is enabled"
        sysctl -w net.ipv6.conf.default.accept_ra=0
        echo 1 > /proc/ccmni/bridge_mode_control
    fi

    # Check CFUN State
    cfun_retry=5
    while [ "$cfun_retry" -gt 0 ]
    do
        cfun_state=$(ql_datacall --nw_radio_state_get)

        if [ "$cfun_state" != "2" ] ; then
            echo "radio state get failed or state is off"
            let cfun_retry--
            if [ "$cfun_retry" -eq 0 ] ; then
                proto_notify_error "$interface" RADIO_OFF
                proto_block_restart "$interface"
                return 1
            fi
            sleep 3
        else
            break
        fi
    done

    # Only allow the first WAN to set ia apn
    if [ "$callid" -eq 1 ] ; then
        echo "Radio on ia:[${iaapn} ${iaiptype} ${iaroamingtype}]"
        ql_datacall --check_ia ${iaapn} ${iaiptype} ${iaroamingtype} "${username}" "${password}" ${auth} ${iabearer_bitmask}
    fi

    imei=$(cat /tmp/imei) >/dev/null 2>&1
    [ -z "$imei" ] && imei=$(ql_datacall --get_imei)
    if [ -z "$imei" ] ; then
        echo "no imei & stop to setup data call"
        proto_notify_error "$interface" NO_IMEI
        proto_block_restart "$interface"
        return 1
    fi
    echo "$imei" > /tmp/imei

    net_srv=$(ubus call service list | grep mtk_netagent)
    if [ -z "$net_srv" ] ; then
       echo "Wait for mtk_netagnet service ready"
       sleep 1
       return 1
    fi

    check_sim_count=0
    sim_status=$(ql_datacall --show_sim_status)
    while [ "$sim_status" != "QL_SIM_STATUS_COMPLETE_READY" ] && [ "$sim_status" != "QL_SIM_STATUS_READY" ]
    do
        if [ ${sim_status} == "QL_SIM_STATUS_SIM_PIN" ]; then
            echo "SIM PIN is enabled"
            proto_notify_error "$interface" SIM_PIN_LOCKED
            proto_block_restart "$interface"
            return 1
        elif [ ${sim_status} == "QL_SIM_STATUS_SIM_PUK" ]; then
            echo "SIM PUK is enabled"
            proto_notify_error "$interface" SIM_PUK_LOCKED
            proto_block_restart "$interface"
            return 1
        elif [ ${sim_status} == "QL_SIM_STATUS_NOT_INSERT" ]; then
            echo "SIM is not inserted"
        fi

        if [ "$check_sim_count" -lt "$timeout" ]; then
            let check_sim_count++
            echo "$sim_status with $check_sim_count"
            sleep 2;
        else
            echo "SIM not initialized"
            proto_notify_error "$interface" SIM_NOT_INITIALIZED
            proto_block_restart "$interface"
            return 1
        fi
        sim_status=$(ql_datacall --show_sim_status)
    done

    # Wait network registartion status
    echo "Check Network status"
    nw_status=$(ql_datacall --check_nw_status)
    echo -n "modem camp on" > /proc/bootprof

    # Avoid duplicate dialing with the ID
    ql_datacall --data_call_deact "$callid"


    echo "starting connection with apn '${apn}' in '${nw_status}' mtu:${mtu}"
    json_init
    json_add_int "call_id" "$callid"
    json_add_string "apn" "$apn"
    json_add_int    "ip_type" "$iptype"
    json_add_int    "roaming_type" "$roamingtype"
    json_add_int    "auth_type" "$auth"
    json_add_string "username" "$username"
    json_add_string "password" "$password"
    json_add_string "bearer_bitmask" "$bearer_bitmask"
    json_add_int "mtu" "$mtu"
    json_add_int "mode" "$mode"

    cmd_args=`json_dump`

    while [ "$retry" -gt 0 ]
    do
        data_call_result=`(ql_datacall --data_call_act "${cmd_args}")`
        json_load "$data_call_result"
        json_get_var result result
        echo "data call result:${result}"
        if [ $result -eq 0 ] ; then
            echo "Connect OK"
            break;
        elif [ $result -eq "-1013" ] ; then
            ql_datacall --data_call_deact "$callid"
            sleep 3
        else
            sleep 3
            if [ "$callid" -eq 1 ] ; then
                ql_datacall --check_ia "${iaapn}" ${iaiptype} ${iaroamingtype} "${username}" "${password}" ${auth} ${iabearer_bitmask}
            fi
            nw_status=$(ql_datacall --check_nw_status)

            let retry--
            if [ "$retry" -eq 0 ] ; then
                echo "Unable to connect"
                proto_notify_error "$interface" CONNECT_FAILED_RETRY_LATER
                proto_block_restart "$interface"
                return 1
            fi
            echo "Data call retry: $retry times to left"
        fi
    done

    json_get_var cid cid
    json_get_var ifname ifname
    json_get_var v4_addr v4_addr
    json_get_var v4_mask v4_mask
    json_get_var v4_gw   v4_gw
    json_get_var odu_addr   odu_addr
    json_get_var odu_dhcp_offset   odu_dhcp_offset
    json_get_var v4_dns1 v4_dns1
    json_get_var v4_dns2 v4_dns2
    json_get_var v4_mtu v4_mtu

    json_get_var v6_addr v6_addr
    json_get_var v6_prefix v6_prefix
    json_get_var v6_prefix_len v6_prefix_len
    json_get_var v6_gw v6_gw
    json_get_var v6_dns1 v6_dns1
    json_get_var v6_dns2 v6_dns2
    json_get_var v6_mtu v6_mtu

    json_get_var mtu mtu
    json_get_var nw_apn nw_apn
    json_get_var qci qci
    json_get_var dl_ambr dl_ambr
    json_get_var ul_ambr ul_ambr

    # Check ifname is up before notify OpenWRT
    # Because of PDN may be activated & deactivated soon by modem during IPv6 global address checking
    if_check=$(ip link show $ifname up)
    if [ -z "$if_check" ] ; then
        echo "$ifname is down & re-connect"
        echo `ip link show $ifname`
        return 1
    fi

    # Correct bridge ifname if it has ccmni interface
    [ "$mode" -eq 1 ] && ql_lan_config.sh set_mode "$vlan" 1

    # ULA workaround: set dhcp.lan.ra_default=1 to force annoucing default route
    if [ ${v6_addr:0:2} == "fc" ] || [ ${v6_addr:0:2} == "fd" ] ; then
        uci set dhcp.lan.ra_default=1
        uci commit dhcp
    fi

    clatd=0

    if [ ${mode} -eq "2" ] ; then
        proto_init_update "$ifname" 1 1
        proto_set_keep 1

        proto_add_data
        json_add_string "cid" "$cid"
        json_add_string "mode" "$mode"
        json_add_string "clatd" "$clatd"
        json_add_string "vlan" "$vlan"
        json_add_string "nw_apn" "$nw_apn"
        json_add_string "qci" "$qci"
        json_add_string "dl_ambr" "$dl_ambr"
        json_add_string "ul_ambr" "$ul_ambr"
        proto_close_data
        proto_send_update "$interface"

        ql_lan_config.sh set_mode "$vlan" 2 "$ifname" "$v4_addr" "$v4_mask" "$v4_gw" "$v4_dns1" "$v4_dns2" "$mtu" "$v6_addr" "$v6_dns1" "$v6_dns2" "$odu_addr" "$odu_dhcp_offset"
    elif [ ${mode} -eq "3" ] ; then
        proto_init_update "$ifname" 1 1
        proto_set_keep 1

        if [ -n "$v4_dns1" ] ; then
            proto_add_dns_server "${v4_dns1}"
        fi
        if [ -n "$v4_dns2" ] ; then
            proto_add_dns_server "${v4_dns2}"
        fi

        if [ -n "$v6_dns1" ] ; then
            proto_add_dns_server "${v6_dns1}"
        fi
        if [ -n "$v6_dns2" ] ; then
            proto_add_dns_server "${v6_dns2}"
        fi

        proto_add_data
        json_add_string "cid" "$cid"
        json_add_string "mode" "$mode"
        json_add_string "clatd" "$clatd"
        json_add_string "vlan" "$vlan"
        json_add_string "nw_apn" "$nw_apn"
        json_add_string "qci" "$qci"
        json_add_string "dl_ambr" "$dl_ambr"
        json_add_string "ul_ambr" "$ul_ambr"
        json_add_string "ifname" "$ifname"
        proto_close_data
        proto_send_update "$interface"

        ql_lan_config.sh set_mode "$vlan" 3 "$ifname" "$v4_addr" "$v4_mask" "$v4_gw" "$v4_dns1" "$v4_dns2" "$mtu" "$v6_addr" "$v6_dns1" "$v6_dns2" "$odu_addr" "$odu_dhcp_offset" "$v6_prefix" "$v6_prefix_len" &

        lan_sh_pid=$!
        proto_add_data
        json_add_string "lan_sh_pid" "$lan_sh_pid"
        proto_close_data
        proto_send_update "$interface"
    else
        echo "Setting up $ifname & update connection info."
        proto_init_update "$ifname" 1
        proto_set_keep 1


        if [ -n "$v4_addr" ] ; then
            proto_add_ipv4_address "${v4_addr}" "${v4_mask}"
        fi
        if [ -n "$v4_gw" ] ; then
            [ $sensitive_log == '1' ] && echo "adding default IPv4 route via ${v4_gw}"
            if [ ${mode} -ne 2 ] ; then
                proto_add_ipv4_route "0.0.0.0" "0" "${v4_gw}" "${v4_addr}"
            fi
        fi
        if [ -n "$v4_dns1" ] ; then
            proto_add_dns_server "${v4_dns1}"
        fi
        if [ -n "$v4_dns2" ] ; then
            proto_add_dns_server "${v4_dns2}"
        fi

        if [ -n "$v6_addr" ] ; then
            proto_add_ipv6_address "${v6_addr}" "128"
        fi
        if [ -n "$v6_prefix" ] ; then
            proto_add_ipv6_prefix "${v6_prefix}/${v6_prefix_len}"
        fi
        if [ -n "$v6_gw" ] ; then
            proto_add_ipv6_route "::0" 0 "$v6_gw"
        fi
        if [ -n "$v6_dns1" ] ; then
            proto_add_dns_server "${v6_dns1}"
        fi
        if [ -n "$v6_dns2" ] ; then
            proto_add_dns_server "${v6_dns2}"
        fi


        # Enable MTU clamping for PDN for both directions
        uci set firewall.@zone[0].mtu_fix='1'
        uci set firewall.@zone[1].mtu_fix='1'
        uci commit firewall

        # The network only returns IPv6 and needs to enable clatd
        if [ -n "$v6_addr" ] && [ -z "$v4_addr" ] ; then
            clatd=1
            clad_if=`uci get network.clatd`
            if [ -z $clad_if ] ; then
                echo "Setup clatd interface"
                uci set network.clatd=interface
                uci set network.clatd.proto='464xlat'
                # Disable ip6prefix setting & perform DNS query with ipv4only.arpa
                # to confirm operator supports clatd function
                # uci set network.clatd.ip6prefix='64:ff9b::/96'
                uci set network.clatd.tunlink='wan'
                uci commit network

                uci set firewall.@zone[1].network='wan wan6 clatd'
                uci set firewall.@zone[1].forward='ACCEPT'
                uci commit firewall
            fi
            ifup clatd
        fi

        proto_add_data
        json_add_string "cid" "$cid"
        json_add_string "mode" "$mode"
        json_add_string "clatd" "$clatd"
        json_add_string "vlan" "$vlan"
        json_add_string "nw_apn" "$nw_apn"
        json_add_string "qci" "$qci"
        json_add_string "dl_ambr" "$dl_ambr"
        json_add_string "ul_ambr" "$ul_ambr"
        json_add_string "v6_prefix" "$v6_prefix"
        proto_close_data
        proto_send_update "$interface"

        #ql_lan_config.sh set_mtu "$vlan" "$mtu" &

        if [ "$vlan" -eq 0 ] ; then
            dns_mode="$(uci -q get dhcp.lan.dns_mode)"
        else
            dns_mode="$(uci -q get dhcp.lan"$vlan".dns_mode)"
        fi
        # If dns_mode is null, use default(DNS Proxy Mode)
        # 1: DNS Proxy Mode
        # 2: DNS Dynamic Mode
        # 3: DNS Static Mode
        [ -z "$dns_mode" ] && dns_mode=1
        if [ "$dns_mode" -eq 1 -o "$dns_mode" -eq 3 ] ; then
            # only update mtu
            ql_lan_config.sh update_dhcp "$vlan" "$mtu" &
        elif [ "$dns_mode" -eq 2 ] ; then
            # update mtu & dns
            ql_lan_config.sh update_dhcp "$vlan" "$mtu" "$v4_dns1" "$v4_dns2" "$v6_dns1" "$v6_dns2" &
        fi

        if [ "$vlan" -gt 0 ] && [ "$ql_conf" -eq 1 ] ; then
            if [ -n "$v4_addr" ] ; then
                ip route add default dev $ifname table $callid
            fi

            if [ -n "$v6_addr" ] ; then
                ip6addr=${v6_prefix}1/${v6_prefix_len}
                ip -6 addr add $ip6addr dev br-lan$vlan

                # set route
                ip -6 route add default dev $ifname table $callid
            fi
            ql_vlan_pdn_map.sh add_map "$vlan" "$callid"
        fi
    fi

    [ "$clatd" -eq 1 ] && /etc/init.d/dnsmasq restart

    if [ $ql_monitor -eq 1 ] ; then
        ql_data_monitor "$interface" "$ifname"
    fi

    return 0
}

proto_ql_datacall_teardown() {

    echo "[MIPC] Stopping network $interface"

    json_load "$(ubus call network.interface.$interface status)"
    json_select data
    json_get_vars mode
    json_get_vars cid
    json_get_vars clatd
    json_get_vars vlan
    json_get_vars v6_prefix
    json_get_vars ifname
    json_get_vars lan_sh_pid

    netd_srv=$(ubus call service list | grep ql_netd)
    ril_srv=$(ubus call service list | grep ql_ril_service)
    if [ -z "$netd_srv" ] || [ -z "$ril_srv" ] ; then
        proto_init_update "*" 0
        proto_send_update "$interface"
        proto_notify_error "$interface" STOPPED
        return
    fi

    [ -z "$clatd" ] && clatd=0
    [ "$clatd" -eq 1 ] && ifdown clatd

    if [ -n "$cid" ] ; then
        echo "Deactivate data call with cid=""$cid"
        ql_datacall --data_call_deact "${cid}"
    fi

    [ -z "$cid" ] && cid=$(echo "$interface" | sed 's/[^0-9]//g')
    pid=$(ps | grep "\"call_id\": ${cid}" | awk '{ print $1}' | head -1)
    kill -9 $pid

    # Terminate ql_lan_config.sh
    if [ -n "$lan_sh_pid" ] ; then
        kill -9 $lan_sh_pid
        ifconfig $ifname down
    fi

    if [ -n "$vlan" -a "$vlan" -gt 0 ]; then
        ql_vlan_pdn_map.sh del_map "$vlan" "$cid"
    fi

    proto_init_update "*" 0
    proto_send_update "$interface"

    uci_mode="$(uci -q get network.$interface.mode)"
    [ -z "$uci_mode" ] && uci_mode="1"
    [ -z "$mode" ] && mode="$(uci -q get network.$interface.mode)"
    # Mode: 1 => Routing 2 => Bridge
    [ -z "$mode" ] && mode="1"

    [ -z "$vlan" ] && return
    if [ ${mode} -eq 1 ] && [ ${uci_mode} -eq 1 ] ; then
        echo "route mode, wan down"
        ql_lan_config.sh reset "$vlan" "$cid" "$v6_prefix" &
    elif [ ${mode} -eq 3 ] ; then
        echo "bridge mode(nat ippt), wan down"
        # get lan_addr
        if [ "$vlan" -eq 0 ] ; then
            section="lan"
        else
            section="lan"$vlan
        fi
        lan_addr=$(uci -q get network.$section.ipaddr)
        ql_lan_config.sh set_mode "$vlan" 1 "$lan_addr"
    else
        echo "bridge mode(ippt only), wan down"
        ql_lan_config.sh set_mode "$vlan" 1
    fi
}

[ -n "$INCLUDE_ONLY" ] || {
    add_protocol ql_datacall
}
