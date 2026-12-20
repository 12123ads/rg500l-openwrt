"""Classify one saved SP Flash Tool session. Never open a transport or run the tool."""
import argparse
import json
from pathlib import Path
import re

from firmware import upgrade
from kernel.mtk import require

BROM = "brom connection. not preloader."
PRELOADER = "preloader exist. connect."
AUXILIARY = frozenset(("HOST-SUPPORTED-COMMANDS", "NOTIFY-INIT-HW", "SET-HOST-INFO",
                       "BOOT-TO", "CAN-HIGHER-USB-SPEED", "SET-RUNTIME-PARAMETER",
                       "START", "PROGRESS-REPORT", "FILE-SYS-OPERATION", "DOWNLOAD-FILE",
                       "UPLOAD-FILE", "END"))


def parse(console, host):
    # The console uses the same misleading 'connect brom' wording for both.
    identity = re.findall(r"^\[\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d)\.\d+\] "
                          r"\[(0x[0-9a-f]+)\] \[info\] +Manifest:", console, re.M)
    start = re.findall(r"^\[00000001\] \[(\d\d:\d\d:\d\d):\d+\] "
                       r"\[Tid(0x[0-9a-f]+)\] \[info\] create new hsession ", host, re.M)
    require(len(start) == 1 and identity == start and host.count("create new hsession ") == 1,
            "different or ambiguous sessions")
    tid = start[0][1]
    scans = re.findall(r"^scan device succeed, symbolic_link: COM://(/dev/ttyACM[0-9]+)@\1@"
                       r"([0-9]+-[0-9]+(?:\.[0-9]+)*)$", console, re.M)
    require(len(scans) == 1 and console.count("scan device succeed") == 1, "unknown or multiple USB ports")
    tty, port = scans[0]
    lines = [line.split("[info] ", 1)[1] for line in host.splitlines() if f"[Tid{tid}] [info] " in line]
    first = "Device friendly name: " + tty
    require(lines.count(first) == 1 and host.count("Device friendly name: ") == 1 and
            host.count(BROM) + host.count(PRELOADER) == 1, "need one matching handshake")
    preloader = PRELOADER in lines
    marker = PRELOADER if preloader else BROM
    require(marker in lines and lines.index(first) < lines.index(marker), "unmatched handshake")
    versions = [line for line in lines if line.startswith("preloader version:")]
    require(versions == (["preloader version: 0x3"] if preloader else []) and
            (not preloader or lines.index(versions[0]) > lines.index(marker)), "ambiguous Preloader version")

    success = "enter DA mode successed."
    require(console.count(success) == 1 and console.count("connect brom successed.") == 1 and
            console.index("scan device succeed") < console.index("connect brom successed.") <
            console.index(success), "no confirmed DA entry")
    ops = re.findall(r"<command>CMD:([A-Z0-9-]+)</command>", host)
    require(len(ops) == host.count("<command>") and "GET-HW-INFO" in ops and
            host.index(marker) < host.index("<command>CMD:GET-HW-INFO"), "incomplete DA trace")
    requested = [op for op in ops if op not in AUXILIARY]
    completed = re.findall(r"^CMD:([A-Z0-9-]+) command execute successed\.$",
                           console.split(success)[1], re.M)
    require(requested == completed and not re.search(r"failed|timed out|error code", console, re.I),
            "command failure or incomplete transcript")
    reboot = requested[-1] == "REBOOT"
    core = requested[:-1] if reboot else requested
    if core == ["GET-HW-INFO", "READ-PARTITION", "READ-PARTITION"]:
        labels = re.findall(r"<command>CMD:READ-PARTITION</command>\s*<arg>\s*"
                            r"<partition>([^<]+)</partition>", host)
        require(labels == ["pmt", "misc"], "unexpected read targets")
        operation = "read-pmt-misc"
    else:
        require(core == ["GET-HW-INFO", "WRITE-PARTITIONS"], "unknown DA operation")
        operation = "write-record"
    return dict(port=port, handshake="preloader-v3" if preloader else "brom",
                operation=operation, da_reboot_ack=reboot, system_return="unverified")


def report(session):
    directory = upgrade.directory(session.absolute())
    host = list((directory / "logs").glob("*/*/host.log"))
    require(len(host) == 1, "need one host log")

    def load(path):
        return upgrade.read(path, 8 << 20).decode("utf-8").replace("\r\n", "\n")

    return parse(load(directory / "console.log"), load(host[0]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    try:
        print(json.dumps(report(parser.parse_args().directory), sort_keys=True))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"STOP: {exc}") from None
