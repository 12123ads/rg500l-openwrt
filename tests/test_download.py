"""Use the pinned procd sources. No test invokes the host reboot syscall."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, ubiprobe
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

#define reboot record_ordinary
#define syscall record_download
#define open(path, flags) open(strrchr(path, '/') + 1, flags)
#include "rg-download.h"

int main(int argc, char **argv)
{
    assert(argc == 2);
    assert(rg_download_ready() == (argv[1][0] == '1'));
    assert(rg_reboot(RB_AUTOBOOT) == 0 && ordinary == RB_AUTOBOOT && !download);
    assert(rg_reboot(RB_POWER_OFF) == 0 && ordinary == RB_POWER_OFF && !download);
    ordinary = 0;
    assert(rg_reboot(RG_DOWNLOAD_EVENT) == -1);
    assert(!ordinary && download == 1);
    return 0;
}
"""


class Download(unittest.TestCase):
    def test_request_and_binding(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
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
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-",
                            "-o", "request"], cwd=root, input=HARNESS.encode(), check=True)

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
                for wrong in (data[:-1], bytes(4)):
                    file.write_bytes(wrong)
                    run(False)
                file.write_bytes(data)
