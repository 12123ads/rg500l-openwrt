"""Controller-side checks for one explicitly selected trial; no network changes on the host."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time

from kernel.mtk import require
from . import check, live


def dns_addresses(source, hostname):
    # curl --interface alone does not constrain the resolver. Query dnsmasq
    # on this trial's LAN and pin the answer while keeping TLS verification.
    require(ipaddress.IPv4Address(source) in ipaddress.IPv4Network(live.LAN+"/24",strict=False),
            "wrong LAN source")
    query = subprocess.run(["dig","-4","-b",source,"@"+live.LAN,hostname,"A",
                            "+short","+time=4","+tries=1","+nosearch"],
                           timeout=7,capture_output=True,text=True)
    addresses = []
    if not query.returncode:
        for line in query.stdout.splitlines():
            try:
                address = ipaddress.IPv4Address(line)
            except ValueError:
                continue  # CNAME
            if address.is_global and not address.is_multicast:
                addresses.append(str(address))
    return addresses


def valid_routes(summary, link):
    # A static IPv6 default and an RA default can coexist. Require at least
    # one per family and reject a route left on a previous cellular link.
    return set(summary.splitlines()) == {"PASS","v4 "+link,"v6 "+link}


def client(dev):
    # SO_BINDTODEVICE keeps an unrelated primary route (such as Wi-Fi) out of the measurement.
    request = bytes.fromhex("5c1701000001000000000000") + b"\x07openwrt\x03org\x00\x00\x01\x00\x01"
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.settimeout(6)
        s.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,dev.encode()+b"\0")
        s.connect((live.LAN,53))
        local = s.getsockname()[0]
        s.send(request)
        reply=s.recv(4096)
        require(reply[:2]==request[:2] and reply[2]&128 and reply[3]&15==0 and
                struct.unpack_from(">H",reply,6)[0]>0, "LAN DNS")
    print("PASS: client UDP DNS",dev,flush=True)
    mtu = min(1500,int((Path("/sys/class/net")/dev/"mtu").read_text()))
    for target,size in ((live.LAN,mtu-28),("1.1.1.1",1200)):
        p=subprocess.run(["ping","-n","-4","-M","do","-I",dev,"-s",str(size),"-c","5",
                          "-i","0.3","-W","2",target],env={**os.environ,"LC_ALL":"C"},
                         capture_output=True,text=True,timeout=14)
        require(p.returncode==0 and "5 received" in p.stdout, "client ICMP "+target)
        print("PASS: client 5/5",target,size,flush=True)
    # Confirm that curl actually used a lease on this subnet and verified TLS.
    successes = 0
    for hostname in ("downloads.openwrt.org", "www.cloudflare.com", "www.baidu.com"):
        addresses = dns_addresses(local,hostname)
        if not addresses:
            print("No LAN DNS result",hostname,flush=True)
            continue
        result = subprocess.run(["curl", "-4", "--noproxy", "*", "--interface", "if!"+dev,
                                 "--resolve",hostname+":443:"+",".join(addresses),
                                 "--connect-timeout", "7", "--max-time", "20", "-fSs",
                                 "-w", "%{local_ip} %{http_code} %{size_download} "
                                 "%{time_connect} %{time_appconnect} %{time_starttransfer}",
                                 "-o", "/dev/null", "https://"+hostname+"/"],
                                text=True,capture_output=True)
        if result.returncode:
            print("HTTPS unavailable",hostname,result.returncode,
                  "TCP/TLS/first byte (s)",*result.stdout.split()[-3:],flush=True)
            continue
        source,status,count,*_ = result.stdout.split()
        require(source==local and int(count)>0,"wrong HTTPS interface")
        if status=="200":
            successes+=1
            print("PASS: client HTTPS",dev,hostname,count,flush=True)
    require(successes >= 2,"fewer than two independent HTTPS responses")


def trial_cycle(hosts, count):
    dev=live.routes()[live.USB]
    def run(script,timeout=16):
        r=check.ssh(live.USB,22,script,hosts,bind=dev,timeout=timeout)
        require(r.returncode==0,"SSH over management failed "+r.stderr[-110:])
        return r.stdout.strip()
    require(run("test -f /etc/rg500l-trial && grep -qw bootslot=a /proc/cmdline && "
                "test $(uci -q get network.wan.proto) = rg500l && cat /tmp/sysinfo/board_name")
                =="cyber,rg500l-eu-aa","unexpected device or mode")
    boot=run("cat /proc/sys/kernel/random/boot_id")
    for index in range(count+1):
        if index:
            require(float(run("cut -d' ' -f1 /proc/uptime"))<255, "trial closing")
            reply=json.loads(run("ubus call rg500l redial",25))
            require(reply.get("accepted") is True, "redial refused")
            time.sleep(2)
        deadline=time.monotonic()+46
        ok=False
        while time.monotonic()<deadline:
            state=json.loads(run("ubus call network.interface.wan status"))
            link=state.get("l3_device","")
            require(run("cat /proc/sys/kernel/random/boot_id")==boot,"unexpected reboot")
            if state.get("up") and re.fullmatch(r"ccmni(?:[0-9]|1[0-9]|20)",link):
                if index and state.get("uptime",1000)>45:
                    time.sleep(1)
                    continue
                summary=run("d="+link+"; "
                     "for f in 4 6; do ip -$f route show default |awk -v v=v$f "
                     "'/ccmni/ {for(i=1;i<=NF;i++) if ($i==\"dev\") print v,$(i+1)}'; done; "
                     "ping -I $d -c 2 -w 4 1.1.1.1 >/dev/null && "
                     "ping6 -I $d -c 2 -w 4 2606:4700:4700::1111 >/dev/null && "
                     "timeout 4 nslookup openwrt.org 127.0.0.1 |grep -q '^Name:' && echo PASS; true")
                if valid_routes(summary,link):
                    print("PASS: dual stack, DNS, routes and USB",index,link,flush=True)
                    ok=True
                    break
            time.sleep(2)
        require(ok,"WAN unavailable following round "+str(index))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client",action="store_true")
    p.add_argument("--cycles",type=int,choices=range(11),default=0)
    args=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.client:
            client(live.routes()[live.LAN])
        else:
            trial_cycle(Path(tmp)/"hosts",args.cycles)
