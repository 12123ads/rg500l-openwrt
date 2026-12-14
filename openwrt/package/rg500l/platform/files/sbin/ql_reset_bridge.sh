#!/bin/sh

# reset bridge
uci -q delete network.lan.gateway
uci -q delete network.lan.dns
uci -q delete network.lan.ip6addr
uci -q delete network.lan.macaddr
uci -q delete dhcp.lan.dhcp_option
uci -q delete dhcp.lan.dns

uci set network.lan.ifname="eth0 eth1 rndis0"
uci set network.lan.ipaddr="192.168.1.1"
uci set network.lan.netmask="255.255.255.0"
uci set network.lan.ip6assign=60
uci set dhcp.lan.start=150
uci set dhcp.lan.limit=100
uci commit

ifup lan
/etc/init.d/dnsmasq restart
