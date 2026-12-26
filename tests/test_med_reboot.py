"""Exercise the real reboot syscall body with peer mode enabled, without rebooting a host."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image

KERNEL = image.kernel_dir() / "linux-6.18.67"


@unittest.skipUnless(shutil.which("cc") and (KERNEL / "kernel/reboot.c").is_file(),
                     "prepared native kernel source and host C compiler required")
class MedReboot(unittest.TestCase):
    def test_peer_keeps_authorized_restart_and_standard_permission_checks(self):
        source = (KERNEL / "kernel/reboot.c").read_text()
        patch = (HERE / "experiments/med-pit-credit.patch").read_text()
        section = re.search(r"(?ms)^--- a/kernel/reboot[.]c\n.*?(?=^--- a/|\Z)", patch)
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            root = Path(directory)
            (root / "kernel").mkdir()
            path = root / "kernel/reboot.c"
            path.write_text(source)
            if section:
                subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], cwd=root,
                               input=section[0], text=True, check=True, capture_output=True)
            patched = path.read_text()
            start = patched.index("SYSCALL_DEFINE4(reboot,")
            body = patched[start:patched.index("\nstatic void deferred_cad", start)]
            fixture = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <linux/reboot.h>
#define __user
#define CONFIG_RG500L_MED_PEER 1
#define IS_ENABLED(x) (x)
#define CAP_SYS_BOOT 22
#define current NULL
#define SYSCALL_DEFINE4(n,t1,a1,t2,a2,t3,a3,t4,a4) static int probe(t1 a1,t2 a2,t3 a3,t4 a4)
struct pid_namespace { void *user_ns; };
static struct pid_namespace initial;
static int allowed = 1, namespace_result, calls, C_A_D, system_transition_mutex;
static bool poweroff_fallback_to_halt;
static char requested[256];
static struct pid_namespace *task_active_pid_ns(void *task) { (void)task; return &initial; }
static bool ns_capable(void *ns, int cap) { assert(ns == initial.user_ns && cap == CAP_SYS_BOOT); return allowed; }
static int reboot_pid_ns(struct pid_namespace *ns, unsigned cmd) { (void)cmd; assert(ns == &initial); return namespace_result; }
static bool kernel_can_power_off(void) { return true; }
static void mutex_lock(int *m) { assert(m == &system_transition_mutex); }
static void mutex_unlock(int *m) { assert(m == &system_transition_mutex); }
static void kernel_restart(const char *cmd) { calls++; strcpy(requested, cmd ? cmd : "normal"); }
static void kernel_halt(void) { abort(); }
static void kernel_power_off(void) { abort(); }
static _Noreturn void do_exit(int code) { (void)code; abort(); }
static long strncpy_from_user(char *out, const char *in, long size) {
    if (!in) return -EFAULT;
    size_t n = strlen(in);
    if (n > (size_t)size) n = size;
    memcpy(out, in, n); out[n] = 0; return n;
}
@BODY@
int main(void) {
    allowed = 0;
    assert(probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART, NULL) == -EPERM);
    assert(calls == 0);
    allowed = 1;
    assert(probe(0, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART, NULL) == -EINVAL);
    assert(calls == 0);
    namespace_result = -EIO;
    assert(probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART, NULL) == -EIO);
    assert(calls == 0);
    namespace_result = 0;
    if (probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART, NULL) != 0)
        return 1;
    assert(calls == 1 && !strcmp(requested, "normal"));
    probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART2, "test");
    assert(calls == 2 && !strcmp(requested, "test"));
    assert(probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART2, NULL) == -EFAULT);
    assert(calls == 2);
    assert(probe(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, 0x123, NULL) == -EINVAL);
    assert(calls == 2 && !poweroff_fallback_to_halt);
    return 0;
}
'''
            def run(text, name):
                c, exe = root / (name + ".c"), root / name
                c.write_text(fixture.replace("@BODY@", text))
                subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-sign-compare",
                                c, "-o", exe], check=True, timeout=10)
                return subprocess.run([exe], cwd=root, capture_output=True, timeout=2)

            good = run(body, "normal")
            self.assertEqual(good.returncode, 0, good.stderr.decode())
            # This is the observed regression: procd stops services, but its final call is denied.
            bad = body.replace("\tmutex_lock(&system_transition_mutex);",
                "\tif (IS_ENABLED(CONFIG_RG500L_MED_PEER) &&\n"
                "\t    (cmd == LINUX_REBOOT_CMD_RESTART || cmd == LINUX_REBOOT_CMD_RESTART2))\n"
                "\t\treturn -EPERM;\n\tmutex_lock(&system_transition_mutex);", 1)
            self.assertNotEqual(run(bad, "old-peer-ban").returncode, 0)
