"""Supervise one explicitly requested USB trial and record observations locally."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time

from . import backup, disk, image, install, live, trial, WORK
from kernel import trial as board
from kernel.mtk import require


def observations():
    names = [p.read_text().strip() for p in Path("/sys/bus/usb/devices").glob("*/product")
             if p.is_file()]
    devices = [n for n in names if n.startswith(("RG500L", "MediaTek"))]
    return devices,live.routes()


def pstore_record(item):
    return board.read(f"if [ -r /sys/fs/pstore/{item}-ramoops-0 ]; then "
                      f"cat /sys/fs/pstore/{item}-ramoops-0; fi")


def capture(folder, previous):
    faults = []
    for item in ("dmesg","console"):
        pstore=pstore_record(item)
        # The ramoops dmesg record survives multiple clean reboots.
        # Compare raw bytes before redaction, never discard a new fault.
        stale = item == "dmesg" and pstore and hashlib.sha256(pstore).digest() == previous
        # Keep even filtered logs local. They can still contain private data.
        denied=rb"command line|chipid|serialno|bootargs|[a-f0-9]{32}|IMEI|IMSI|iccid|meid|msisdn|subscriber"
        lines=[s for s in pstore.splitlines() if not re.search(denied,s,re.I)]
        (folder/(item+".log")).write_bytes(b"\n".join(lines)+b"\n")
        if stale:
            print("INFO: unchanged pre-trial dmesg-ramoops-0")
            continue
        if re.search(rb"Kernel panic|\bOops:|BUG: unable to handle|NETDEV WATCHDOG:",pstore,re.I):
            faults.append(item)
        for line in lines:
            if re.search(rb"Linux version |Kernel panic|RG500L-OPENWRT|RG500L trial|Call trace:|\b[Oo]ops:",line):
                print(item,line.decode(errors="replace")[:115])
    return faults


def pin_trial(folder):
    # Publishing another build must not change the image being installed.
    candidate = folder / image.BOOT.name
    raw = image.BOOT.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    with candidate.open("xb") as out:
        out.write(raw)
    (folder/"image.sha256").write_text(digest+"\n")
    return candidate, digest


def pin_package(folder):
    # The directory is private and unique to this trial. Revalidate the
    # complete set in install() immediately before checking the device.
    package = folder / "install"
    package.mkdir(mode=0o700)
    parts = install.candidate(disk.OUTPUT)
    for i, name in install.SLOTS.items():
        (package/name).write_bytes(parts[i])
    (package/"SHA256SUMS").write_bytes((disk.OUTPUT/"SHA256SUMS").read_bytes())
    expected = {i: install.padded_digest(data, backup.SIZES[i]) for i, data in parts.items()}
    return package, expected


def supervise(folder, apk, *, reuse=False, install_a=False, reuse_installed=False):
    require(sum((reuse,install_a,reuse_installed)) <= 1, "choose a single trial mode")
    installed = install_a or reuse_installed
    os.umask(0o077)
    folder.mkdir(parents=True,exist_ok=False)
    before=board.read(board.BOOT_ID).strip()
    previous=hashlib.sha256(pstore_record("dmesg")).digest()
    if installed:
        package,_=pin_package(folder)
        print("Checking installed A" if reuse_installed else "Checking and installing read-only A trial",flush=True)
        install.install(write=True,package=package,reuse=reuse_installed)
    else:
        candidate,digest=pin_trial(folder)
        print("Checking and starting one A trial",digest,flush=True)
        board.trial_image(candidate,trial.preflight,write=True,reuse=reuse)
    started=time.monotonic()
    last=None
    ok=False
    checked=set()
    tried={}
    hosts=folder/"known_hosts"
    while time.monotonic()-started<450:
        try:
            now=int(time.monotonic()-started)
            names,addr=observations()
            observation=(names,addr)
            if observation!=last:
                print(now,"USB",names,"management",addr,flush=True)
                last=observation
            if "RG500L-EU" in names and now>6:
                try:
                    after=board.read(board.BOOT_ID).strip()
                except subprocess.CalledProcessError:
                    after=None
                if after and len(after)==36 and after!=before:
                    print(now,"ADB returned")
                    faults=capture(folder, previous)
                    ctrl=board.control()
                    guard = install.guard if installed else board.guard
                    guard(after,ctrl)
                    board.check_running()
                    guard(after,ctrl)
                    print("PASS: recovered B, signed root, PMT and ECC")
                    require(not faults,"new kernel or network fault in "+str(faults))
                    require(ok,"trial ended before validating both management links")
                    return
            for name,dev in addr.items():
                if name in checked or now-tried.get(name,-30)<8:
                    continue
                tried[name]=now
                try:
                    live.inspect(name,dev,hosts,apk and name==live.LAN,installed=installed)
                    checked.add(name)
                    ok=checked=={live.LAN,live.USB}
                except (ValueError,subprocess.SubprocessError,OSError) as error:
                    print(now,dev,"not ready",str(error)[:210],flush=True)
        except FileNotFoundError:
            pass  # USB may disappear between sysfs enumeration and reading the model.
        time.sleep(1)
    raise RuntimeError("no verified return to B within 450 seconds")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("label")
    parser.add_argument("--apk", action="store_true")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reuse-installed-a-and-reboot",action="store_true",
                      help="require all three A partitions to match, only change boot control")
    mode.add_argument("--install-a-and-trial",action="store_true",
                      help="replace the original A root, signature and boot for one supervised trial")
    mode.add_argument("--write-boot-a-and-reboot",action="store_true")
    mode.add_argument("--reuse-boot-a-and-reboot",action="store_true",
                      help="require existing signed boot_a to match in full, only update boot control")
    args=parser.parse_args()
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}",args.label),"invalid label")
    supervise(WORK/"log"/args.label,args.apk,reuse=args.reuse_boot_a_and_reboot,
              install_a=args.install_a_and_trial,reuse_installed=args.reuse_installed_a_and_reboot)
