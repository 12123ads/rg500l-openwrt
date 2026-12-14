// SPDX-License-Identifier: GPL-2.0-only
// Memory-only OpenWrt, with an independent return timer for trial boots.
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/utsname.h>
#include <unistd.h>

static int kmsg = 1;
#define report(fmt, ...) dprintf(kmsg, "RG500L-PROBE " fmt "\n", ##__VA_ARGS__)

static void read_text(const char *path, char *buf, size_t cap)
{
    int fd = open(path, O_RDONLY);
    ssize_t n = -1;
    if (fd >= 0) {
        n = read(fd, buf, cap - 1);
        close(fd);
    }
    buf[n < 0 ? 0 : n] = 0;
    buf[strcspn(buf, "\n")] = 0;
}

static void guard(int qemu)
{
    // Never mark an A trial good. Reboot even if services fail to appear.
    for (int i = 0; i < 176; ++i) {
        if (!access("/tmp/rg-ready", F_OK)) {
            report("%s OK", qemu ? "QEMU" : "A boot");
            break;
        }
        usleep(500000);
    }
    report("returning to bootloader");
    reboot(qemu ? RB_POWER_OFF : RB_AUTOBOOT);
    _exit(1);
}

int main(void)
{
    char cpu[32], cmd[2048], model[128];
    struct utsname u;
    if (getpid() != 1)
        return 1;
    if (mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) ||
        mount("proc", "/proc", "proc", 0, NULL) ||
        mount("sysfs", "/sys", "sysfs", 0, NULL))
        return 1;
    kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    uname(&u);
    read_text("/proc/cmdline", cmd, sizeof(cmd));
    read_text("/sys/firmware/devicetree/base/model", model, sizeof(model));
    read_text("/sys/devices/system/cpu/online", cpu, sizeof(cpu));
    report("pid=1 kernel=%s arch=%s cpu=%s model=%s", u.release, u.machine, cpu, model);
    int qemu = strstr(cmd, "rgtest=qemu") && !strcmp(model, "linux,dummy-virt");
    if (!qemu && !strstr(cmd, "bootslot=a"))
        return 1;
    pid_t pid = fork();
    if (pid < 0)
        return 1;
    if (!pid)
        guard(qemu);
    setenv("PATH", "/sbin:/bin:/usr/sbin:/usr/bin", 1);
    execl("/sbin/procd", "procd", "-d", "0", (char *)NULL);
    return 1;
}
