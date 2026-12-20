"""Use the pinned procd sources. No test invokes the host reboot syscall."""
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, ubiprobe
from kernel import pack

MODE = "/watchdog@10007000/reboot-mode"

HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/reboot.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <string.h>
#include <unistd.h>

static int ordinary, download;

static int record_ordinary(int event)
{
    ordinary = event;
    return 0;
}

static int record_download(long number, unsigned int first, unsigned int second,
                           unsigned int event, const char *cmd)
{
    assert(number == SYS_reboot && first == LINUX_REBOOT_MAGIC1);
    assert(second == LINUX_REBOOT_MAGIC2 && event == LINUX_REBOOT_CMD_RESTART2);
    assert(!strcmp(cmd, "download"));
    download++;
    return -1;
}

#include <sys/stat.h>
static const char *blocked;
static int error;
static int presence(const char *path, struct stat *buf)
{
    if (blocked && !strcmp(path, blocked)) {
        errno = error;
        return error ? -1 : 0;
    }
    errno = ENOENT;
    return -1;
}
#define lstat presence
#define reboot record_ordinary
#define syscall record_download
#define open(path, flags) open(strrchr(path, '/') + 1, flags)
#include "rg-download.h"

struct ubus_context;
struct ubus_object;
struct ubus_request_data;
struct blob_attr { int len; };
enum { UBUS_STATUS_INVALID_ARGUMENT = 2, UBUS_STATUS_NOT_SUPPORTED = 8 };
static int container, shutdown_requests;
static int is_container(void) { return container; }
static int blob_len(struct blob_attr *msg) { return msg->len; }
static void procd_shutdown(int event)
{
    assert(event == RG_DOWNLOAD_EVENT);
    shutdown_requests++;
}

@HANDLER@

int main(int argc, char **argv)
{
    assert(argc == 2);
    int ready = argv[1][0] == '1';
    struct blob_attr msg = {1};
    assert(rg_download_ready() == ready);
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == UBUS_STATUS_INVALID_ARGUMENT);
    msg.len = 0;
    container = 1;
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == UBUS_STATUS_NOT_SUPPORTED);
    assert(!shutdown_requests);
    container = 0;
    assert(rg_restart_allowed());
    const char *paths[] = {
        "/proc/device-tree/nfi@11005000/nand@0/rg500l,aonly",
        "/proc/device-tree/nfi@11005000/nand@0/rg500l,resident",
        "/proc/device-tree/nfi@11005000/nand@0/rg500l,ubi-test",
        "/proc/device-tree/nfi@11005000/nand@0/rg500l,scratch-test",
        "/proc/device-tree/chosen/rg500l,action",
        "/rom/sbin/rgfull"
    };
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
        blocked = paths[i];
        error = EACCES;
        assert(!rg_restart_allowed());
        error = 0;
        assert(!rg_restart_allowed());
        assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
               == UBUS_STATUS_NOT_SUPPORTED);
        assert(!shutdown_requests);
    }
    blocked = NULL;
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == (ready ? 0 : UBUS_STATUS_NOT_SUPPORTED));
    assert(shutdown_requests == ready);
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == UBUS_STATUS_NOT_SUPPORTED);
    assert(shutdown_requests == ready);
    assert(rg_reboot(RB_AUTOBOOT) == 0 && ordinary == RB_AUTOBOOT && !download);
    assert(rg_reboot(RB_POWER_OFF) == 0 && ordinary == RB_POWER_OFF && !download);
    ordinary = 0;
    assert(rg_reboot(RG_DOWNLOAD_EVENT) == -1);
    assert(!ordinary && download == 1);
    return 0;
}
"""


def source_archive():
    """The locked procd tarball named by package/system/procd/Makefile."""
    makefile = WORK / "openwrt/package/system/procd/Makefile"
    text = makefile.read_text()
    date = re.search(r"^PKG_SOURCE_DATE:=(\S+)$", text, re.M)
    version = re.search(r"^PKG_SOURCE_VERSION:=(\S+)$", text, re.M)
    if not date or not version:
        return None
    name = "procd-{}~{}".format(date.group(1).replace("-", "."),
                                version.group(1)[:8])
    for suffix in (".tar.zst", ".tar.gz", ".tar.xz", ".tar.bz2"):
        path = WORK / "openwrt/dl" / (name + suffix)
        if path.is_file():
            return path
    return None


class Download(unittest.TestCase):
    def test_request_and_binding(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as folder:
            root = Path(folder)
            archive = source_archive()
            self.assertIsNotNone(archive, "missing locked procd sources")
            subprocess.run(["tar", "-xf", archive, "--strip-components=1"], cwd=root, check=True)
            subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0", "-i",
                            HERE / "target/procd-download.patch"], cwd=root, check=True)
            cc, env = ubiprobe.toolchain()
            sdk = WORK / "openwrt/staging_dir/target-aarch64_cortex-a53_musl/usr/include"
            subprocess.run([cc, "-Os", "-std=gnu99", "-Wall", "-Werror", "-Wmissing-declarations",
                            "-DHAS_UDEBUG", "-I", sdk, "-I.", "-c", "system.c", "state.c"],
                           cwd=root, env=env, check=True)
            source = (root / "system.c").read_text()
            start = source.index("static int system_reboot_download(")
            handler = source[start:source.index("\n}", start) + 2]
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-x", "c", "-", "-o", "request"],
                           cwd=root, input=HARNESS.replace("@HANDLER@", handler).encode(), check=True)

            def run(ready):
                subprocess.run([root / "request", str(int(ready))], cwd=root, check=True)

            run(False)
            dtb = root / "board.dtb"
            dtb.write_bytes(pack.device_tree())
            attrs = ("offset", "mask", "mode-download")
            for name in attrs:
                cells = subprocess.check_output(["fdtget", "-t", "bx", dtb, MODE, name]).split()
                (root / name).write_bytes(bytes(int(cell, 16) for cell in cells))
            run(True)
            for name in attrs:
                file = root / name
                data = file.read_bytes()
                file.unlink()
                run(False)
                for wrong in (data[:-1], bytes(4), data + b"\0", data + data):
                    file.write_bytes(wrong)
                    run(False)
                file.write_bytes(data)


class GuestRestart(unittest.TestCase):
    def test_requires_exact_reset_event(self):
        from firmware.sim import restart
        request = "RG-REQUEST reboot\n"
        reset = "RG-RESTART event=1 command=- value=a5a5b6c0 writes=1\n"
        clear = "RG-NORMAL cleared download request\n"
        done = "reboot: Restarting system\n"
        for bad in (reset.replace("c0", "c9"), reset.replace("b6", "b0"),
                    reset.replace("writes=1", "writes=2"), reset.replace("event=1", "event=3"),
                    reset + reset, "", "RG-RESTART-STOP\n" + reset):
            with self.assertRaises(ValueError):
                restart.check("stale", request + clear + bad + done, fixed=True)
        with self.assertRaises(ValueError):
            restart.check("stale", request + reset + done, fixed=True)

    def test_nand_rejects_restart_trial(self):
        from firmware import image
        from unittest.mock import patch
        with patch.object(image, "check_kernel"):
            with self.assertRaisesRegex(ValueError, "normal restart"):
                ubiprobe.check_kernel(image.RESTART_LAB, b"")


class HostTrace(unittest.TestCase):
    console = """[2026-12-17 11:01:02.111111] [0x1234] [info] Manifest: file
scan device succeed, symbolic_link: COM:///dev/ttyACM0@/dev/ttyACM0@1-1.4
connect brom successed.
enter DA mode successed.
CMD:GET-HW-INFO command execute successed.
CMD:READ-PARTITION command execute successed.
CMD:READ-PARTITION command execute successed.
"""
    prefix = "[00000002] [11:01:03:000001] [Tid0x1234] [info] "
    host = ("[00000001] [11:01:02:111115] [Tid0x1234] [info] create new hsession 0x1\n" +
            prefix + "Device friendly name: /dev/ttyACM0\n" +
            prefix + "brom connection. not preloader.\n" +
            "<command>CMD:GET-HW-INFO</command>\n" +
            "<command>CMD:READ-PARTITION</command><arg><partition>pmt</partition></arg>\n" +
            "<command>CMD:READ-PARTITION</command><arg><partition>misc</partition></arg>\n")

    def test_identical_console_two_protocols(self):
        from firmware.downloadtrace import BROM, PRELOADER, parse
        preloader = self.host.replace(BROM, PRELOADER + "\n" + self.prefix + "preloader version: 0x3")
        for h, kind in ((self.host, "brom"), (preloader, "preloader-v3")):
            report = parse(self.console, h)
            self.assertEqual(report["handshake"], kind)
            self.assertEqual(report["operation"], "read-pmt-misc")
            self.assertFalse(report["da_reboot_ack"])
            with_ack = parse(self.console + "CMD:REBOOT command execute successed.\n",
                             h + "<command>CMD:REBOOT</command>")
            self.assertTrue(with_ack["da_reboot_ack"])
            self.assertEqual(with_ack["system_return"], "unverified")

    def test_reject_unpaired_or_interrupted_trace(self):
        from firmware.downloadtrace import BROM, PRELOADER, parse
        for bad in (self.host.replace(BROM, ""), self.host.replace(BROM, PRELOADER),
                    self.host.replace("ttyACM0", "ttyACM1"), self.host.replace("misc", "boot_a"),
                    self.host.replace("11:01:02", "22:01:02"), self.host.replace("0x1234", "0x1235"),
                    self.host + self.prefix + PRELOADER, self.host + "<command>CMD:WRITE-PARTITIONS</command>",
                    self.host + "<command>CMD:ERASE</command>"):
            with self.assertRaises(ValueError):
                parse(self.console, bad)
        for bad in (self.console.replace("enter DA mode successed.", ""), self.console + "failed",
                    self.console + self.console, self.console.split("CMD:READ-PARTITION")[0]):
            with self.assertRaises(ValueError):
                parse(bad, self.host)


class DownloadReturn(unittest.TestCase):
    def setUp(self):
        import datetime
        from firmware import downloadtrace
        self.launch = int(datetime.datetime(2026, 12, 17, 11, 1, 2).timestamp())
        self.trace = downloadtrace.parse(HostTrace.console, HostTrace.host)
        sample = ("07b660b1-1234-4999-aa00-123456789012 612.43 " + "a"*64 + " " + "b"*64 +
                  " ccmni1 11 RG-ABHEALTH count=1 result=checked\n")
        self.before = dict(start=self.launch-45, end=self.launch-12, port="1-1.4", key="c"*64, sample=sample)
        sample = sample.replace("07b66", "00066").replace("ccmni1", "ccmni17").replace("count=1", "count=2")
        self.after = dict(self.before, sample=sample, start=self.launch+645, end=self.launch+658)

    def test_offline(self):
        import json
        from firmware import downloadreturn as dr
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logs = folder/"logs/run/one"
            logs.mkdir(parents=True)
            (folder/"console.log").write_text(HostTrace.console)
            (logs/"host.log").write_text(HostTrace.host)
            for label, record in (("before", self.before), ("after", self.after)):
                (folder/label).write_text(json.dumps(record))
            result = dr.verify(folder, folder/"before", folder/"after")
            self.assertEqual(result["system_return"], "observed-confirmed-a")
            self.assertEqual(result["automatic_return"], "unverified")
            self.assertTrue(result["ccmni_changed"])
            self.assertFalse(result["da_reboot_ack"])
            subprocess.run(["sh", "-n", "-c", dr.OBSERVE], check=True)
            self.assertNotIn("--reserve-download", dr.OBSERVE)
            self.assertNotIn("reboot_download", dr.OBSERVE)

    def test_ab_return(self):
        import json
        from unittest.mock import patch
        from firmware import backup, downloadreturn as dr

        def sample(record, slot, n):
            own = f"0f0{n}0100"
            peer = "0e000100"
            control = own + peer if slot == "a" else peer + own
            status = dict(result="ok", model=8, active=slot, state="confirmed", control=control,
                          serial=8, batch="e"*32, trust="verified", online_upgrade=False, pair=None,
                          phase="await-return" if slot == "a" else "complete",
                          matched_pairs=13 if slot == "a" else 16, reason="")
            header = "00414230ffffffff" + control + "ff"*16
            row = record["sample"].split(" RG-ABHEALTH")[0]
            return dict(record, sample=json.dumps(status) + "\n" + (header + "\n")*4 + row + "\n")

        subprocess.run(["sh", "-n", "-c", dr.OBSERVE_AB], check=True)
        pmt = (backup.ORIGINAL / "mtd49").read_bytes()
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            logs = folder/"logs/run/one"
            logs.mkdir(parents=True)
            (folder/"console.log").write_text(HostTrace.console)
            (logs/"host.log").write_text(HostTrace.host)
            (folder/"pmt.bin").write_bytes(pmt)
            hosts = folder/"hosts"
            hosts.write_text("192.168.77.1 ssh-ed25519 example\n")
            for slot in ("a", "b"):
                before, after = sample(self.before, slot, 1), sample(self.after, slot, 2)
                misc = bytearray(1048576)
                for pos in range(2048, len(misc), 262144):
                    misc[pos:pos+32] = bytes.fromhex(before["sample"].splitlines()[1])
                (folder/"misc.bin").write_bytes(misc)
                for label, record in (("before", before), ("after", after)):
                    with patch.object(dr, "usb_port", return_value=record["port"]), patch.object(
                            dr.time, "time", side_effect=[record["start"], record["end"]]), patch.object(
                            dr.subprocess, "check_output", return_value=record["sample"].encode()) as run:
                        dr.capture_ab(hosts, "usbtest", folder/label)
                        self.assertEqual(run.call_args.args[0][-1], dr.OBSERVE_AB)
                result = json.loads(subprocess.check_output([
                    "python3", "-B", "-m", "firmware.downloadreturn", "verify-ab", folder,
                    folder/"before", folder/"after"]))
                def receipt(record):
                    line, rest = record["sample"].split("\n", 1)
                    status = dict(json.loads(line), matched_pairs=None, evidence="receipt")
                    return dict(record, sample=json.dumps(status) + "\n" + rest)
                new = receipt(after if slot == "a" else sample(self.after, slot, 0))
                self.assertEqual(dr.correlate_ab(receipt(before), new, self.trace, self.launch,
                                                 pmt, misc)["active"], slot)
                self.assertEqual(result["system_return"], "observed-confirmed-" + slot)
                self.assertEqual(result["automatic_return"], "unverified")
                self.assertEqual(result["public_https"], "unverified")
                events = dict(intervention=False, events=[
                    dict(time=self.launch+offset, port="1-1.4", action=action, usb=usb)
                    for offset, action, usb in ((1, "remove", "1d6b:0104"), (2, "add", "0e8d:0003"),
                                                (60, "add", "1d6b:0104"))])
                window = before["end"], self.launch, after["start"]
                self.assertEqual(dr.usb_evidence(result, events, *window)["automatic_return"], "unverified")
                events["events"][1]["port"] = "1-1.5"
                with self.assertRaises(ValueError):
                    dr.usb_evidence(result, events, *window)
                for path in (folder/"before", folder/"after"):
                    path.unlink()
                for old, new in (("00066", "07b66"), ("b"*64, "d"*64), ("e"*32, "a"*32),
                                 ("confirmed", "pending"), ("ffffffff\n", "fffffffe\n")):
                    bad = dict(after, sample=after["sample"].replace(old, new, 1))
                    with self.assertRaises(ValueError):
                        dr.correlate_ab(before, bad, self.trace, self.launch, pmt, misc)
                for bad in (dict(after, key="0"*64), dict(after, port="1-1.3"),
                            sample(self.after, slot, 1), sample(self.after, slot, 3)):
                    with self.assertRaises(ValueError):
                        dr.correlate_ab(before, bad, self.trace, self.launch, pmt, misc)
                for trace in (dict(self.trace, operation="write-record"), dict(self.trace, port=None)):
                    with self.assertRaises(ValueError):
                        dr.correlate_ab(before, after, trace, self.launch, pmt, misc)
                misc[2048+31] ^= 1
                with self.assertRaises(ValueError):
                    dr.correlate_ab(before, after, self.trace, self.launch, pmt, misc)

    def test_misleading_return(self):
        from firmware import downloadreturn as dr
        for bad in (dict(self.trace, operation="write-record"), dict(self.trace, port="1-1.5")):
            with self.assertRaises(ValueError):
                dr.correlate(self.before, self.after, bad, self.launch)
        for bad in (dict(self.after, key="0"*64), dict(self.after, port="1-1.3"),
                    dict(self.after, start=self.launch+500, end=self.launch+515),
                    dict(self.after, start=self.launch+1850, end=self.launch+1851)):
            with self.assertRaises(ValueError):
                dr.correlate(self.before, bad, self.trace, self.launch)
        for old, new in (("00066", "07b66"), ("count=2", "count=0"), ("count=2", "count=3"),
                         ("ccmni17", "ccmni21"), (" 11 ", " 7 "), ("612.43", "296.43"),
                         ("a"*64, "e"*64), ("b"*64, "e"*64), ("checked", "reset")):
            bad = dict(self.after, sample=self.after["sample"].replace(old, new))
            with self.assertRaises(ValueError):
                dr.correlate(self.before, bad, self.trace, self.launch)

    def test_capture_pins_usb_and_ssh(self):
        from unittest.mock import patch
        from firmware import downloadreturn as dr
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)/"before"
            hosts = Path(name)/"hosts"
            hosts.write_text("192.168.77.1 ssh-ed25519 example\n")
            with patch.object(dr, "usb_port", return_value="1-1.4"), patch.object(
                    dr.subprocess, "check_output", return_value=self.before["sample"].encode()) as run:
                dr.capture(hosts, "usbtest", dest)
                command = run.call_args.args[0]
                self.assertIn("HostKeyAlgorithms=ssh-ed25519", command)
                self.assertIn("StrictHostKeyChecking=yes", command)
                self.assertIn("usbtest", command)
                self.assertEqual(command[-1], dr.OBSERVE)
                with self.assertRaises(ValueError):
                    dr.capture(hosts, "usbtest", dest)
                self.assertEqual(run.call_count, 1)
            hosts.write_text(hosts.read_text()*2)
            with self.assertRaises(ValueError):
                dr.trust(hosts)
