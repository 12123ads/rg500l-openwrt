"""Use the pinned procd sources. No test invokes the host reboot syscall."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, fullimage, ubiprobe
from kernel import pack
from tests.test_fullprocd import source_archive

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

static int marker, helper, allow;
static int presence(const char *path, int mode)
{
    assert(mode == F_OK);
    int state = !strcmp(path, "/rom/sbin/rgfull") ? helper : marker;
    errno = state == -1 ? EACCES : ENOENT;
    return state == 1 ? 0 : -1;
}
static int admission(const char *path, const char *name, const char *action, char *end)
{
    assert(!strcmp(path, "/rom/sbin/rgfull") && !strcmp(name, "rgfull"));
    assert(!strcmp(action, "check-download") && !end);
    if (!helper) return -1;
    _exit(allow ? 0 : 1);
}
#define access presence
#define execl admission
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
    marker = -1;
    assert(!rg_restart_allowed());
    marker = 1;
    assert(!rg_restart_allowed());
    helper = 1;
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == UBUS_STATUS_NOT_SUPPORTED);
    assert(!shutdown_requests);
    marker = 0;
    assert(!rg_restart_allowed());
    marker = allow = 1;
    assert(system_reboot_download(NULL, NULL, NULL, "reboot_download", &msg)
           == (ready ? 0 : UBUS_STATUS_NOT_SUPPORTED));
    assert(shutdown_requests == ready);
    assert(rg_reboot(RB_AUTOBOOT) == 0 && ordinary == RB_AUTOBOOT && !download);
    assert(rg_reboot(RB_POWER_OFF) == 0 && ordinary == RB_POWER_OFF && !download);
    ordinary = 0;
    assert(rg_reboot(RG_DOWNLOAD_EVENT) == -1);
    assert(!ordinary && download == 1);
    return 0;
}
"""


class Download(unittest.TestCase):
    def test_before_migration(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            root = Path(tmp)

            def put(name, value):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(str(value) + "\n")
                return path

            put("tmp/sysinfo/board_name", "cyber,rg500l-eu-aa")
            put("proc/device-tree/nfi@11005000/nand@0/rg500l,aonly", "")
            put("proc/device-tree/chosen/rg500l,action", "aonly")
            put("proc/device-tree/chosen/rg500l,layout-sha256", fullimage.load_layout().digest)
            put("proc/cmdline", "bootslot=a")
            (root / "overlay").mkdir()
            (root / "overlay/.fs_state").symlink_to("2")
            program = b"sample".ljust(228500, b"\xff")
            for i, name, size in ((0, "preloader", 4194304), (1, "preloader_backup", 2097152),
                                  (3, "misc", 1048576)):
                for key, value in dict(name=name, size=size, writesize=4096, erasesize=262144,
                                       flags=0, bad_blocks=0, ecc_failures=0, corrected_bits=0).items():
                    put(f"sys/class/mtd/mtd{i}/{key}", value)
                if i != 3:
                    put(f"dev/mtd{i}ro", "").write_bytes(bytes(262144) + program)

            node = "sys/bus/platform/drivers/syscon-reboot-mode/10007000.watchdog:reboot-mode/of_node/"
            for key, value in (("offset", 36), ("mask", 15), ("mode-download", 9)):
                put(node + key, "").write_bytes(value.to_bytes(4, "big"))

            # Redirect all device paths to detached regular files.
            source = (HERE / "full/startup-check.sh").read_text()
            for directory in ("proc", "sys", "tmp", "overlay", "dev", "etc"):
                source = source.replace("/" + directory + "/", "./" + directory + "/")
            source = source.replace("./dev/null", "/dev/null").replace('[ -c "', '[ -f "')
            source = source.replace("44e0f2f892464987cd42d4cc1631cec6c2845b95a7c1d2bd9dba02a2cc577451",
                                    hashlib.sha256(program).hexdigest())
            script = """ubus() { echo '"reboot_download":{}'; }
""" + source
            misc = root / "dev/mtd3ro"

            def probe(operation, expected, reason="", body=script):
                before = misc.read_bytes()
                result = subprocess.run(["sh", "-c", body, "probe", operation],
                                        cwd=root, text=True, capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertEqual(before, misc.read_bytes())
                return result.stdout

            data = bytearray(1048576)
            for count in range(8):
                record = bytes.fromhex(f"00414230ffffffff0f{count:02x}010000000100") + b"\xff" * 16
                for i in range(4):
                    start = i * 262144 + 2048
                    data[start:start + 32] = record
                misc.write_bytes(data)
                for mode in ("migrate", "upgrade", "download"):
                    limit = 4 if mode == "upgrade" else 3
                    reason = "invalid" if count == 7 else "slot-switch" if count > limit else ""
                    output = probe(mode, int(count > limit), reason)
                    if count <= 6:
                        self.assertIn(f"count={count} copies=4", output)
            for i in range(4):
                start = i * 262144 + 2048
                data[start + 9] = 0
                data[start + 31] = 0
            misc.write_bytes(data)
            probe("upgrade", 1, "invalid")
            for count in range(8):
                for i in range(4):
                    offset = i * 262144 + 2048
                    data[offset:offset+16] = bytes.fromhex(f"00414230ffffffff0f{count:02x}01000e000100")
                misc.write_bytes(data)
                for mode in ("migrate", "upgrade", "download"):
                    denied = count > (4 if mode == "upgrade" else 3)
                    output = probe(mode, int(denied), "slot-switch" if denied and count < 7 else "")
                    if mode == "download" and count == 5:
                        self.assertIn("binding=valid ubus=present acm=unseen", output)
                        self.assertIn("brom=untested", output)
                        self.assertNotIn("PASS:", output)
                    if mode == "download" and count == 3:
                        for invalid in (script.replace("reboot_download", "other", 1),
                                        script.replace("'; }", "'; return 1; }", 1)):
                            probe(mode, 1, "download request unavailable", invalid)
                        put(node + "mask", "").write_bytes(bytes(4))
                        probe(mode, 1, "download binding")
                        put(node + "mask", "").write_bytes((15).to_bytes(4, "big"))
                        gadget = root / "sys/kernel/config/usb_gadget/rg"
                        (gadget / "functions/acm.GS0").mkdir(parents=True)
                        link = gadget / "configs/c.1/serial"
                        link.parent.mkdir(parents=True)
                        link.symlink_to("../../functions/acm.GS0")
                        self.assertIn("acm=linked at_download=untested", probe(mode, 0))
                        link.unlink()
            for i in range(4):
                data[i * 262144 + 2057] = int(i == 0)
            misc.write_bytes(data)
            probe("upgrade", 1, "mirrors")
            for i in range(4):
                start = i * 262144 + 2048
                data[start + 9] = 3
                data[start + 16:start + 32] = bytes.fromhex("01000e000100" + "a5" * 10)
            misc.write_bytes(data)
            probe("download", 0)
            data[start + 31] ^= 1
            misc.write_bytes(data)
            for operation in ("download", "migrate", "upgrade"):
                probe(operation, 1, "mirrors")
            misc.write_bytes(data[:start + 31])
            probe("download", 1, "short control record")
            put("sys/class/mtd/mtd3/ecc_failures", 1)
            probe("upgrade", 1, "ecc_failures")
            (root / "dev/mtd1ro").write_bytes(bytes(262144) + program[:-1])
            probe("migrate", 1, "unknown preloader_backup")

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
