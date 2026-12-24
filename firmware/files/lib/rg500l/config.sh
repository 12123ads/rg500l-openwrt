#!/bin/sh
# USB identity is an existing per-unit record or a newly generated one.
RG_MACS=/etc/rg500l/macs
rg_macs_ok() {
    [ -f "$1" ] && [ ! -L "$1" ] && [ "$(wc -c <"$1")" = 72 ] &&
    LC_ALL=C awk '
        NF != 4 {exit 1}
        {for(i=1;i<=4;i++){
            m=tolower($i)
            if(length(m)!=17 || m=="00:00:00:00:00:00" ||
               m !~ /^[0-9a-f][02468ace]:/ || used[m]++ || split(m,a,":")!=6) exit 1
            for(j=1;j<=6;j++) if(a[j] !~ /^[0-9a-f][0-9a-f]$/) exit 1
        }}
        END {if(NR!=1) exit 1}
    ' "$1"
}

rg_identity() {
    local file addr sep port eth0 eth1 usb host
    [ -d /etc/rg500l ] && [ ! -L /etc/rg500l ] || return 1
    if [ ! -e "$RG_MACS" ]; then
        [ ! -L "$RG_MACS" ] || return 1
        file=$(mktemp /etc/rg500l/.identity.XXXXXXXX) || return 1
        sep=
        for port in eth0 eth1 usb0 host; do
            addr=$(hexdump -v -n 5 -e '1/1 ":%02x"' /dev/urandom) || return 1
            printf '%s02%s' "$sep" "$addr" >>"$file" || return 1
            sep=' '
        done
        echo >>"$file" && rg_macs_ok "$file" && mv "$file" "$RG_MACS" || return 1
    fi
    rg_macs_ok "$RG_MACS" && read -r eth0 eth1 usb host < "$RG_MACS" || return 1
    for port in eth0 eth1; do
        if uci -q get "network.$port.macaddr" >/dev/null; then
            addr=$eth0
            [ "$port" = eth0 ] || addr=$eth1
            [ "$(uci -q get "network.$port.macaddr")" = "$addr" ] || return 1
            [ "$(uci -q get "network.$port.name")" = "$port" ] || return 1
            continue
        fi
        addr=$eth0
        [ "$port" = eth0 ] || addr=$eth1
        uci set "network.$port=device" &&
        uci set "network.$port.name=$port" &&
        uci set "network.$port.macaddr=$addr" || return 1
    done
    uci commit network
}
