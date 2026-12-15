"""Host-only acceptance of an already running RG500L-EU RAM trial. Never flashes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from kernel.mtk import require
from . import PRIVATE, WORK
from .check import SSH_OPTIONS, login, port, service_checks, ssh

LAN = "192.168.78.1"
USB = "192.168.77.1"


def routes():
    links = {}
    for item in json.loads(subprocess.check_output(["ip","-j","-4","address","show"])):
        for a in item.get("addr_info", []):
            for host in (LAN,USB):
                if a["local"].rsplit(".",1)[0]==host.rsplit(".",1)[0]:
                    links[host]=item["ifname"]
    return links


def verify_root(mounts):
    locations = {"/rom": ("/dev/ubiblock0_0","squashfs","ro"),
                 "/overlay": ("tmpfs","tmpfs","rw"), "/": ("overlay","overlay","rw")}
    seen = set()
    for line in mounts.splitlines():
        source, target, fs, flags, *_ = line.split()
        if target not in locations:
            continue
        node, kind, mode = locations[target]
        require(target not in seen and (source,fs)==(node,kind) and mode in flags.split(","),
                "unexpected mount at " + target)
        seen.add(target)
    require(seen==locations.keys(), "missing installed system mount")


def inspect(host,dev,hosts,apk=False,*,installed=False):
    def run(script):
        p = ssh(host,22,script,hosts,bind=dev,timeout=30)
        require(p.returncode==0,f"SSH {host} failed {p.returncode}: {p.stderr[-210:]}")
        return p.stdout
    require(run("cat /tmp/sysinfo/board_name").strip()=="cyber,rg500l-eu-aa","wrong board")
    require(run("grep -ow bootslot=a /proc/cmdline && test -f /etc/rg500l-trial").strip()=="bootslot=a",
            "not a trial boot")
    if installed:
        verify_root(run("cat /proc/mounts"))
        require(run("cat /sys/class/ubi/ubi0/mtd_num /sys/class/ubi/ubi0/ro_mode "
                    "/sys/class/ubi/ubi0_0/name /sys/class/mtd/mtd29/ecc_failures").split()
                == ["29","1","rootfs","0"], "wrong installed root volume or ECC failure")
        print("PASS: read-only mtd29, SquashFS and temporary overlay",flush=True)
    service_checks(run)
    state = json.loads(run("ubus call rg500l status"))
    print("INFO:",host,dev,state.get("modem"),state.get("state"),flush=True)
    opts=["ssh",*SSH_OPTIONS,"-o",f"UserKnownHostsFile={hosts}","-B",dev,"root@"+host]
    https=port()
    with subprocess.Popen([*opts[:-1],"-N","-o","ExitOnForwardFailure=yes","-L",
                           f"127.0.0.1:{https}:127.0.0.1:443",opts[-1]]) as tunnel:
        try:
            for i in range(15):
                try:
                    login(https)
                    break
                except ConnectionRefusedError:
                    time.sleep(0.4)
            else:
                raise RuntimeError("LuCI tunnel failed")
        finally:
            tunnel.terminate()
    run("set -e; uci set network.lan.ipaddr=192.168.78.9; "
        "test $(uci get network.lan.ipaddr) = 192.168.78.9; uci revert network.lan.ipaddr; "
        "test $(uci get network.lan.ipaddr) = 192.168.78.1")
    if apk:
        pkg,=(WORK/"openwrt/bin/packages/aarch64_cortex-a53/base").glob("ethtool-[0-9]*.apk")
        blob=pkg.read_bytes()
        digest=hashlib.sha256(blob).hexdigest()
        remote="/usr/share/rg500l/packages/"+pkg.name
        require(run("sha256sum "+remote).split()[0]==digest,"offline APK differs from build")
        run("set -e; test ! -e /usr/sbin/ethtool; apk --no-network add ethtool; "
            "ethtool --version; apk --no-network del ethtool; test ! -e /usr/sbin/ethtool")
        print("PASS: same-build APK install/run/remove",pkg.name,flush=True)
    print("PASS: management",dev,host,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout",type=int,default=120)
    parser.add_argument("--apk",action="store_true")
    args=parser.parse_args()
    pending = {LAN,USB}
    failures = {}
    until=time.monotonic()+args.timeout
    with tempfile.TemporaryDirectory() as tmp:
        while pending and time.monotonic()<until:
            for host, dev in routes().items():
                if host not in pending:
                    continue
                try:
                    inspect(host,dev,Path(tmp)/"hosts",apk=args.apk and host==LAN)
                except (ValueError, OSError, subprocess.SubprocessError) as e:
                    if failures.get(host) != str(e):
                        failures[host]=str(e)
                        print("WAIT",host,str(e)[:220],flush=True)
                else:
                    pending.remove(host)
            if pending:
                time.sleep(3)
    require(not pending,"management not verified on "+str(sorted(pending)))


if __name__=="__main__":
    main()
