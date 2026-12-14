"""Test a running B trial over both host paths before explicit confirmation."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from rg500l import devicecheck
from rg500l.rootfs import require

from . import trial, verify

GATEWAY = "192.168.1.1"


def host(*args):
    return subprocess.check_output(args, text=True, timeout=22, env={**os.environ, "LC_ALL": "C"})


def check_link(name):
    require(
        re.fullmatch("[A-Za-z0-9_.-]{1,15}", name) and not name.startswith("-"), "invalid interface"
    )
    root = Path("/sys/class/net") / name
    mtu = int((root / "mtu").read_text())
    require(1280 <= mtu <= 1500, f"{name}: unexpected MTU {mtu}")
    route = json.loads(host("ip", "-j", "route", "get", "1.1.1.1", "oif", name))[0]
    require(route.get("dev") == name and route.get("gateway") == GATEWAY, f"{name}: wrong route")
    summary = host(
        "ping", "-n", "-I", name, "-M", "do", "-c", "6", "-W", "2", "-s", str(mtu - 28), GATEWAY
    )
    require(" 0% packet loss" in summary, f"{name}: packet loss")
    page = host(
        "curl",
        "--noproxy",
        "*",
        "--max-time",
        "8",
        "--interface",
        "if!" + name,
        "-ksS",
        "-w",
        "\n%{http_code}",
        "https://" + GATEWAY + "/cgi-bin/luci/",
    )
    # LuCI can return a normal login form with HTTP 403 for an anonymous request.
    html, _, code = page.rpartition("\n")
    require(
        code in ("200", "403") and "LuCI" in html and "luci_username" in html,
        f"{name}: LuCI login missing",
    )
    for address in ("1.1.1.1", "2606:4700:4700::1111"):
        host("ping", "-n", "-I", name, "-c", "3", "-W", "2", address)
    print(f"PASS: {name} MTU {mtu}, LuCI, IPv4 + IPv6 forwarding")


def check_wan(status):
    require(
        status.get("up") is True
        and status.get("proto") == "ql_datacall"
        and re.fullmatch("ccmni[0-9]+", status.get("l3_device", "")),
        "cellular WAN down",
    )
    require(
        all(status.get(k) for k in ("ipv4-address", "ipv6-address", "dns-server")),
        "dual stack or DNS missing",
    )
    defaults = {r.get("target") for r in status.get("route", []) if r.get("mask") == 0}
    require({"0.0.0.0", "::"} <= defaults, "missing cellular default route")


def accept(pkg, lan, usb, confirm=False):
    start = trial.read(devicecheck.BOOT_ID).strip()
    initial = trial.control()
    trial.check_running(pkg)
    verify.check_mounts(trial.run("cat /proc/mounts"), live=True)
    trial.run(
        'test "$(uci -q get usb.config.start_role)" = device && '
        'test "$(cat /sys/devices/platform/11201000.usb/role_mode)" = device && '
        'test "$(cat /sys/class/udc/11201000.usb/state)" = configured && '
        '! pidof switch_otg_daemon'
    )
    require(lan != usb, "need distinct USB and Ethernet ports")
    for name in (lan, usb):
        check_link(name)
    driver = (Path("/sys/class/net") / usb / "device/driver").resolve().name
    require(driver == "rndis_host", "not RNDIS")
    trial.run(
        'test "$(uname -r)" = 5.15.150 && test -d /sys/class/net/eth0 && '
        'test -d /sys/class/net/eth1 && test "$(cat /sys/class/net/rndis0/carrier)" = 1'
    )
    trial.run(
        'test "$(cat /sys/class/net/eth0/carrier)" = 1 || test "$(cat /sys/class/net/eth1/carrier)" = 1 || exit 1'
    )
    check_wan(json.loads(trial.run("ubus call network.interface.wan status")))
    trial.run("nft list table inet fw4 >/dev/null && nslookup openwrt.org 127.0.0.1 >/dev/null")
    require(len(trial.read("cat /proc/modules").splitlines()) >= 171, "missing boot modules")
    require(
        trial.read(devicecheck.BOOT_ID).strip() == start and trial.control() == initial,
        "boot changed",
    )
    print("PASS: B health checks, cellular, DNS, firewall and boot modules")
    if confirm:
        require(re.fullmatch("0e0001000f0[0-5]0000", initial), "not an unconfirmed B trial")
        require(
            float(trial.run("cat /proc/uptime").split()[0]) < 360,
            "outside trial confirmation window",
        )
        trial.choose(initial, trial.B)
        print("PASS: verified B success flag in all four copies, A preserved")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--lan", required=True)
    parser.add_argument("--usb", required=True)
    parser.add_argument("--confirm", action="store_true", help="mark a healthy B trial successful")
    args = parser.parse_args()
    accept(args.package, args.lan, args.usb, args.confirm)
