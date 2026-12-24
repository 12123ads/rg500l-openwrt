"""Use the pinned procd sources. No test invokes the host reboot syscall."""
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image
from kernel import pack

MODE = "/watchdog@10007000/reboot-mode"

HARNESS = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <signal.h>
#include <errno.h>
#include <linux/reboot.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <sys/reboot.h>

struct uloop_process { pid_t pid; void (*cb)(struct uloop_process *, int); };
struct ubus_context { int id; };
struct ubus_object;
struct ubus_request_data { int id; };
struct blob_attr { int len; };
enum { UBUS_STATUS_INVALID_ARGUMENT=2, UBUS_STATUS_NOT_SUPPORTED=8, UBUS_STATUS_UNKNOWN_ERROR=9 };
static int container, shutdown_requests, completions, deferred, result, download;
static struct uloop_process *child;
static struct timespec test_time;
static struct ubus_context context;
static struct ubus_request_data request = {42};
static int is_container(void) { return container; }
static int blob_len(struct blob_attr *msg) { return msg->len; }
static int uloop_process_add(struct uloop_process *p) { child=p; return 0; }
static void ubus_defer_request(struct ubus_context *ctx,struct ubus_request_data *req,
                               struct ubus_request_data *copy)
{
    assert(ctx==&context && req==&request);
    *copy=*req;
    deferred++;
}
static void ubus_complete_deferred_request(struct ubus_context *ctx,struct ubus_request_data *copy,int rc)
{
    assert(ctx==&context && copy->id==request.id && completions<deferred);
    result=rc;
    completions++;
}
static void procd_shutdown(int event)
{
    assert(completions==deferred && !result && event==(int)LINUX_REBOOT_CMD_RESTART2);
    shutdown_requests++;
}
static int record_download(long number,unsigned first,unsigned second,unsigned event,const char *cmd)
{
    assert(number==SYS_reboot && first==LINUX_REBOOT_MAGIC1 && second==LINUX_REBOOT_MAGIC2);
    assert(event==LINUX_REBOOT_CMD_RESTART2 && !strcmp(cmd,"download"));
    download++;
    return -1;
}
static const char *local(const char *path) { return strrchr(path,'/')+1; }
static int file_status(const char *path,struct stat *st)
{
    int ret=lstat(local(path),st);
    if (!ret) st->st_uid=0;
    return ret;
}
#define open(path, flags) openat(AT_FDCWD, local(path), flags)
#define lstat file_status
#define fork() 42
#define clock_gettime(id, stamp) (*(stamp)=test_time,0)
#define reboot(event) (event)
#define syscall record_download
#define RG_DOWNLOAD_UBUS
#include "rg-download.h"
#undef open

static int submit(struct blob_attr *msg)
{
    return system_reboot_download(&context,NULL,&request,"reboot_download",msg);
}

static void write_file(const char *name,const char *data,size_t size)
{
    int fd=open(name,O_CREAT|O_TRUNC|O_WRONLY,0600);
    assert(fd>=0 && write(fd,data,size)==(ssize_t)size && !close(fd));
}

int main(int argc,char **argv)
{
    assert(argc==3);
    int ready=argv[1][0]=='1', b=argv[2][0]=='b';
    const char *selector=b?"rg500l,ab-b":"rg500l,ab-a";
    write_file("model","cellular\ngeneric\n8\n",19);
    write_file("rg500l,action",b?"ab-b":"ab-a",5);
    write_file("mtd_num",b?"42\n":"29\n",3);
    write_file(selector,"",0);
    write_file("rg500l-resident-state","confirmed\n",10);
    assert(rg_download_ready()==ready);
    struct blob_attr msg={1};
    assert(submit(&msg)==UBUS_STATUS_INVALID_ARGUMENT);
    container=1;
    assert(submit(NULL)==UBUS_STATUS_NOT_SUPPORTED);
    container=0;
    if (ready) {
        const char *reservation=local(RG_RESERVATION);
        for (int i=0;i<6;i++) {
            test_time=(struct timespec){.tv_nsec=100};
            assert(!submit(NULL) && child && child->pid==42 && deferred==i+1);
            assert(submit(NULL)==UBUS_STATUS_NOT_SUPPORTED && !shutdown_requests && completions==i);
            if (i) write_file(reservation,"",0);
            if (i==2) test_time.tv_sec=RG_TIMEOUT;
            if (i==3) write_file("rg500l-resident-state","pending\n",8);
            if (i==4) assert(!chmod(reservation,0644));
            if (i==5) { test_time.tv_sec=RG_TIMEOUT; test_time.tv_nsec--; }
            child->cb(child,i==1?256:0);
            child->cb(child,0);
            assert(completions==i+1 && result==(i==5?0:UBUS_STATUS_NOT_SUPPORTED));
            assert(shutdown_requests==(i==5));
            if (i) assert(!unlink(reservation));
            if (i==3) write_file("rg500l-resident-state","confirmed\n",10);
        }
        assert(rg_reboot(RB_AUTOBOOT)==RB_AUTOBOOT && !download);
        assert(rg_reboot(RG_EVENT)==-1 && download==1);
    }
    assert(submit(NULL)==UBUS_STATUS_NOT_SUPPORTED && shutdown_requests==ready);
    assert(!unlink(selector));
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
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            root = Path(folder)
            archive = source_archive()
            self.assertIsNotNone(archive, "missing locked procd sources")
            subprocess.run(["tar", "-xf", archive, "--strip-components=1"], cwd=root, check=True)
            subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0", "-i",
                            HERE / "target/procd-download.patch"], cwd=root, check=True)
            cc, env = image.toolchain()
            sdk = WORK / "openwrt/staging_dir/target-aarch64_cortex-a53_musl/usr/include"
            subprocess.run([cc, "-Os", "-std=gnu99", "-Wall", "-Werror", "-Wmissing-declarations",
                            "-DHAS_UDEBUG", "-I", sdk, "-I.", "-c", "system.c", "state.c"],
                           cwd=root, env=env, check=True)
            # Keep the actual event handler, replacing only unavailable host SDK declarations.
            header = root / "rg-download.h"
            header.write_text(re.sub(r'^#include [<"](?:libubox/uloop.h|libubus.h|container.h|procd.h)[>"]$', "", header.read_text(), flags=re.M))
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-x", "c", "-", "-o", "request"],
                           cwd=root, input=HARNESS.encode(), check=True)

            def run(ready):
                for slot in "ab":
                    subprocess.run([root / "request", str(int(ready)), slot], cwd=root, check=True)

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
