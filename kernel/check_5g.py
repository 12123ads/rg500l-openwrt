"""Check a filtered pstore console from the RG500L RAM boot, without device access."""
import argparse
import re
from pathlib import Path


def check(text, forward=False, burst=False):
    lines = [line.split("RG500L-PROBE ", 1)[1] for line in text.splitlines()
             if "RG500L-PROBE " in line]
    if sum(line.startswith("pid=1 kernel=") for line in lines) != 1:
        raise ValueError("expected one diagnostic boot")
    if re.search(r"Kernel panic|Oops:|BUG:|Call trace:|Unable to handle kernel|MD exception stage|jffs2: Error", text):
        raise ValueError("kernel fault")
    patterns = [
        r"pid=1 kernel=6\.18\.67-rg500l arch=aarch64 cpu=0-3 model=MediaTek .*",
        r"UBI mtd=29 ro=1 volume=rootfs",
        r"verified /rom release=\S+ ECC failures=0",
        *(name + r" RAM overlay, files=[1-9]\d*" for name in
          ("nvcfg", "nvdata", "nvram", "protect_f", "protect_s", "mdota", "mdota2")),
        r"handshake md1:4",
        r"SIM QL_SIM_STATUS_(?:COMPLETE_)?READY",
        r"service QL_NW_SERVICE_FULL",
        r"MIPC sim=MIPC_SIM_STATUS_(?:COMPLETE_)?READY nw=MIPC_NW_REGISTER_STATE_(?:HOME|ROAMING)",
        r"atcid=\d* CPIN ready=yes lengths=\d+,\d+,\d+",
        r"C5GREG=[15] RAT=11",
        r"activation result=0",
        r"WAN ccmni\d+ IPv4=ok IPv6=ok DNS=ok rx=[1-9]\d* tx=[1-9]\d*",
        *([r"IPv4 1200-byte payload received=24/24",
           r"IPv6 1200-byte payload received=24/24",
           r"post-test md1:4 rx=[1-9]\d* tx=[1-9]\d*"] if burst else []),
        r"data stage=probe exit=0",
        r"modem stage=data exit=0",
        r"A boot OK",
        r"returning to bootloader",
    ]
    if forward:
        for group in ("usb0", "eth[01]"):
            if not any(re.fullmatch(r'forwarded "?' + group + r'"? replies=(?:[5-9]|[1-9]\d+)', line.strip())
                       for line in lines):
                raise ValueError(f"fewer than five forwarded replies on {group}")
    it = iter(lines)
    for pattern in patterns:
        if not any(re.fullmatch(pattern, line.strip()) for line in it):
            raise ValueError(f"missing or out of order: {pattern}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("console", type=Path)
    parser.add_argument("--forward", action="store_true",
                        help="also require five cellular replies to both USB and Ethernet")
    parser.add_argument("--burst", action="store_true",
                        help="verify 24 large packets per address family and final modem state")
    args = parser.parse_args()
    try:
        check(args.console.read_text(errors="replace"), args.forward, args.burst)
    except ValueError as error:
        parser.exit(1, f"FAIL: {error}\n")
    print("PASS: RG500L diagnostic boot, SIM ready, 5G registered, IPv4 + IPv6 and DNS")
    if args.burst:
        print("PASS: 24/24 IPv4 and 24/24 IPv6 replies, 1200-byte payload")
    if args.forward:
        print("PASS: cellular IPv4 replies forwarded to Ethernet and USB")
