"""Failure modes of the RAM-only modem acceptance gate."""
import unittest

from kernel.check_5g import check


def console():
    stages = [
        "pid=1 kernel=6.18.67-rg500l arch=aarch64 cpu=0-3 model=MediaTek evb6890v1_64_cpe",
        "UBI mtd=29 ro=1 volume=rootfs",
        "verified /rom release=r23809-234f1a2efa ECC failures=0",
        *(f"{name} RAM overlay, files=1" for name in
          ("nvcfg", "nvdata", "nvram", "protect_f", "protect_s", "mdota", "mdota2")),
        "handshake md1:3",
        "handshake md1:4",
        "SIM QL_SIM_STATUS_COMPLETE_READY",
        "service QL_NW_SERVICE_FULL",
        "MIPC sim=MIPC_SIM_STATUS_COMPLETE_READY nw=MIPC_NW_REGISTER_STATE_HOME",
        "atcid=322 CPIN ready=yes lengths=29,29,38",
        "C5GREG=1 RAT=11",
        "activation result=0",
        "WAN ccmni3 IPv4=ok IPv6=ok DNS=ok rx=37 tx=82",
        "IPv4 1200-byte payload received=24/24",
        "IPv6 1200-byte payload received=24/24",
        'forwarded "eth1" replies=5',
        'forwarded "usb0" replies=5',
        "post-test md1:4 rx=88 tx=93",
        "data stage=probe exit=0",
        "modem stage=data exit=0",
        "A boot OK",
        "returning to bootloader",
    ]
    return "".join(f"[ {n}.000001] RG500L-PROBE {s}\n" for n, s in enumerate(stages))


class Check5G(unittest.TestCase):
    def test_complete(self):
        check(console())
        check(console(), forward=True, burst=True)

    def test_reject_missing_burst(self):
        for pattern in ("received=24/24", "post-test md1:4"):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                check(console().replace(pattern, "absent"), burst=True)

    def test_reject_missing_replies(self):
        for port in ("eth1", "usb0"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                check(console().replace(f'"{port}" replies=5', f'"{port}" replies=4'), forward=True)

    def test_reject_partial_success(self):
        for old, new in [
            ("md1:4", "md1:2"), ("C5GREG=1", "C5GREG=2"), ("RAT=11", "RAT=7"),
            ("IPv6=ok", "IPv6=fail"), ("DNS=ok", "DNS=fail"), ("rx=37", "rx=0"),
            ("nvram RAM", "missing"), ("ro=1", "ro=0"), ("exit=0", "exit=1"),
            ("activation result=0", "Oops:"),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                check(console().replace(old, new))

    def test_reject_corrupt(self):
        for text in (console() * 2, "Oops: fault\n" + console(), console()[300:]):
            with self.assertRaises(ValueError):
                check(text)
