"""Dedicated USB management port identity and ADB transport binding."""
import json
from pathlib import Path
import re
import subprocess
import time
from contextvars import ContextVar

from kernel.mtk import require

HOST = "192.168.77.1"
NET = Path("/sys/class/net")
USB = Path("/sys/bus/usb/devices")
PORT = r"[0-9]+-[0-9]+(?:\.[0-9]+)*"
_DEADLINE = ContextVar("accept_deadline", default=None)


def _run(args, timeout=15):
    deadline = _DEADLINE.get()
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        require(timeout > 0, "readiness deadline expired")
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    require(result.returncode == 0, "field command failed")
    return result.stdout.decode("ascii").replace("\r\n", "\n")


def usb_port(interface):
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface), "invalid USB interface")
    usb = (NET / interface / "device").resolve(strict=True).parent
    require(re.fullmatch(PORT, usb.name) and (usb / "product").read_text().strip() ==
            "RG500L-EU USB management", "not the dedicated USB management port")
    route = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "get", HOST], timeout=5))
    require(len(route) == 1 and route[0]["dev"] == interface and "gateway" not in route[0],
            "management route is not directly over USB")
    return usb.name


def identify(ctx):
    root = (USB / ctx.port).resolve(strict=True)
    require(ctx.port == "1-1.4" and root.name == ctx.port and
            (root / "idVendor").read_text().strip() == "1d6b" and
            (root / "idProduct").read_text().strip() == "0104", "wrong development USB")
    interfaces = [p for p in NET.iterdir() if (p / "device").resolve().parent == root]
    require(len(interfaces) == 1 and
            (interfaces[0] / "device/driver").resolve(strict=True).name == "cdc_ether" and
            usb_port(interfaces[0].name) == ctx.port, "ambiguous or indirect ECM")
    return interfaces[0].name


def _transport(text, port):
    rows = [line.split() for line in text.splitlines() if line.strip()]
    require(len(rows) == 2 and rows[0] == ["List", "of", "devices", "attached"] and
            rows[1][1:2] == ["device"], "require one online ADB transport")
    attrs = rows[1][2:]
    ids = [x.split(":")[1] for x in attrs if re.fullmatch(r"transport_id:[1-9]\d*", x)]
    require([x for x in attrs if x.startswith("usb:")] == ["usb:" + port] and
            len(ids) == 1 and sum(x.startswith("transport_id:") for x in attrs) == 1,
            "ADB transport is not bound to ECM port")
    return ids[0]
