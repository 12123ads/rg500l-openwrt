"""Watch a transient RG500L diagnostic boot on the specified two local links."""
import argparse
import json
import os
import subprocess
import sys
import time


def run(*args):
    return subprocess.run(args, text=True, capture_output=True, timeout=8, env={**os.environ, "LC_ALL": "C"})


def check(dev, target):
    reply = run("curl", "-fsS", "--max-time", "2", "--noproxy", "*", "--interface", "if!"+dev,
                "http://"+target+"/kernel.txt")
    if reply.returncode or reply.stdout.strip() != "6.18.67-rg500l":
        return False
    mtu = min(1500, int(open("/sys/class/net/"+dev+"/mtu").read()))
    ping = run("ping", "-n", "-I", dev, "-c", "5", "-i", "0.25", "-M", "do", "-s", str(mtu-28), "-W", "1", target)
    print(dev, target, reply.stdout.strip(), mtu, ping.stdout.splitlines()[-2:], flush=True)
    return ping.returncode == 0 and " 0% packet loss" in ping.stdout


def check_forward(links):
    # No host route changes. The RAM firewall maps only ICMP on the on-link
    # test alias to an external target. Check reply counters in pstore too.
    stop = time.monotonic() + 68
    ready = set()
    while time.monotonic() < stop:
        for prefix, dev in links.items():
            if prefix in ready:
                continue
            reply = run("curl", "-fsS", "--max-time", "1", "--noproxy", "*",
                        "--interface", "if!" + dev, "http://" + prefix + ".1/forward.txt")
            if reply.returncode or not reply.stdout.strip().startswith("ccmni"):
                continue
            ping = run("ping", "-4", "-n", "-I", dev, "-c", "5", "-i", "0.25",
                       "-M", "do", "-s", "1200", "-W", "1", prefix + ".2")
            print("forward", dev, reply.stdout.strip(), ping.stdout.splitlines()[-2:], flush=True)
            if ping.returncode == 0 and " 0% packet loss" in ping.stdout:
                ready.add(prefix)
        if len(ready) == len(links):
            break
        time.sleep(.5)
    return ready


def watch(devices, seconds=180, forward=False):
    seen = set()
    links = {}
    deadline = time.monotonic()+seconds
    while time.monotonic() < deadline:
        items = json.loads(run("ip", "-j", "-4", "address", "show").stdout)
        for item in items:
            dev = item["ifname"]
            if dev not in devices:
                continue
            for info in item["addr_info"]:
                prefix = info["local"].rsplit(".", 1)[0]
                if prefix not in ("192.168.76", "192.168.77", "192.168.78") or prefix in seen:
                    continue
                if check(dev, prefix+".1"):
                    seen.add(prefix)
                    links[prefix] = dev
        if len(seen) >= 2:
            break
        time.sleep(.5)
    if links and forward:
        return check_forward(links)
    return seen


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lan")
    parser.add_argument("usb")
    parser.add_argument("--forward", action="store_true", help="also probe IPv4 forwarding via 5G")
    args = parser.parse_args()
    passed = watch([args.lan, args.usb], forward=args.forward)
    sys.exit(0 if "192.168.77" in passed and len(passed) == 2 else 1)
