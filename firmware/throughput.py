"""Measure a bounded IPv4 HTTPS download via RG500L USB or LAN, excluding proxies."""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

from kernel.mtk import require


def measure(interface, url, size, *, run=subprocess.check_output, net=Path("/sys/class/net")):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", interface)
            and interface != "lo", "invalid interface")
    require(1 <= size <= 64 << 20, "specify 1 to 67108864 bytes")
    parts = urlsplit(url)
    require(parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
            and parts.port in (None, 443) and not parts.fragment and not parts.query
            and re.fullmatch(r"[A-Za-z0-9.-]+", parts.hostname) and parts.netloc == parts.hostname,
            "expected a plain HTTPS test file URL")
    routes = json.loads(run(["ip", "-j", "-4", "route", "show", "default", "dev", interface],
                            text=True, timeout=5))
    require(len(routes) == 1 and routes[0].get("gateway") in ("192.168.77.1", "192.168.78.1"),
            "select the interface with the RG500L default gateway")
    gateway = routes[0]["gateway"]
    route, = json.loads(run(["ip", "-j", "-4", "route", "get", gateway, "oif", interface],
                            text=True, timeout=5))
    source = route["prefsrc"]
    require(route["dev"] == interface and ipaddress.IPv4Address(source) in
            ipaddress.ip_network(gateway + "/24", strict=False), "unexpected source route")
    answers = run(["dig", "-4", "-b", source, "+short", "+timeout=4", "+tries=1",
                   "@" + gateway, parts.hostname, "A"], text=True, timeout=7)
    addresses = [ipaddress.IPv4Address(line) for line in answers.splitlines()
                 if re.fullmatch("[0-9.]+", line)]
    require(addresses and addresses[0].is_global, "no public IPv4 answer from modem")
    addr = str(addresses[0])
    path, = json.loads(run(["ip", "-j", "-4", "route", "get", addr, "oif", interface],
                           text=True, timeout=5))
    require(path.get("gateway") == gateway and path.get("dev") == interface
            and path.get("prefsrc") == source, "unexpected outbound route")
    counter = net / interface / "statistics/rx_bytes"
    before = int(counter.read_text())
    result = run(["curl", "-q", "--fail", "--silent", "--noproxy", "*", "-4", "--interface",
                  "if!" + interface, "--resolve", parts.hostname + ":443:" + addr,
                  "--max-filesize", str(size), "--connect-timeout", "8", "--max-time", "90",
                  "--output", "/dev/null", "--write-out",
                  "%{local_ip} %{remote_ip} %{http_code} %{ssl_verify_result} %{size_download} %{time_total}",
                  url], text=True, timeout=95).split()
    elapsed = float(result[5])
    received = int(counter.read_text()) - before
    require(result[:5] == [source, addr, "200", "0", str(size)] and received >= size
            and 0 < elapsed <= 91, "incomplete or misrouted download")
    return dict(interface=interface, gateway=gateway, bytes=size, elapsed_s=elapsed,
                https_mbit_s=round(size * 8 / elapsed / 1e6, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface")
    parser.add_argument("url")
    parser.add_argument("size", type=int, help="expected file length in bytes, maximum 64 MiB")
    args = parser.parse_args()
    try:
        print(json.dumps(measure(args.interface, args.url, args.size)))
    except (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
        print("STOP: download or route validation failed:", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
