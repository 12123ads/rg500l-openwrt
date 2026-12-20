// SPDX-License-Identifier: GPL-2.0-only
/* QEMU virt only: read-only signed SquashFS, disposable configuration. */
#define _GNU_SOURCE
#include <fcntl.h>
#ifdef GPIO_TEST
#include <glob.h>
#endif
#include <linux/if.h>
#include <mtd/mtd-user.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); reboot(RB_POWER_OFF); _exit(1); } } while (0)

static void copy(const char *from, const char *to, mode_t mode)
{
    char buf[4096];
    ssize_t n;
    int in = open(from, O_RDONLY | O_NOFOLLOW);
    int out = open(to, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, mode);
    CHECK(in >= 0 && out >= 0);
    while ((n = read(in, buf, sizeof(buf))) > 0)
        CHECK(write(out, buf, n) == n);
    CHECK(!n && !close(in) && !close(out));
}

#ifdef TIMER_TEST
/* Only after the QEMU model check. Populate blank simulator pages once. */
static void trial(void)
{
    static const char name[] = "NAND simulator partition 3\n";
    char text[64];
    unsigned char page[4096], original[4096];
    int fd = open("/sys/class/mtd/mtd3/name", O_RDONLY | O_NOFOLLOW);
    CHECK(fd >= 0 && read(fd, text, sizeof(text)) == sizeof(name)-1 &&
          !memcmp(name, text, sizeof(name)-1) && !close(fd));
    fd = open("/control", O_RDONLY | O_NOFOLLOW);
    memset(page, 255, sizeof(page));
    memcpy(page + 2048, "\0AB0", 4);
    CHECK(fd >= 0 && read(fd, page + 2056, 8) == 8 && !close(fd));
    fd = open("/dev/mtd3", O_RDWR | O_NOFOLLOW);
    struct mtd_info_user info;
    CHECK(fd >= 0 && !ioctl(fd, MEMGETINFO, &info));
    CHECK(info.size == 1048576 && info.erasesize == 262144 && info.writesize == 4096 &&
          info.type == MTD_NANDFLASH);
    for (int i = 0; i < 4; i++) {
        int pos = i * 262144;
        CHECK(pread(fd, original, 4096, pos) == 4096);
        for (int j=0; j<4096; j++) CHECK(original[j] == 255);
        CHECK(pwrite(fd, page, 4096, pos) == 4096);
    }
    CHECK(!close(fd));
    const char *preinit = "/new/lib/preinit/02_default_set_state";
    CHECK(!mount("/hook", preinit, NULL, MS_BIND, NULL));
    CHECK(!mount(NULL, preinit, NULL, MS_BIND|MS_REMOUNT|MS_RDONLY, NULL));
}
#endif

int main(void)
{
    char model[64];
    static const char expected[] = "linux,dummy-virt";
    CHECK(getpid() == 1);
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));
    int fd = open("/proc/device-tree/model", O_RDONLY);
    CHECK(fd >= 0 && read(fd, model, sizeof(model)) == sizeof(expected) &&
          !memcmp(model, expected, sizeof(expected)) && !close(fd));
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
#ifdef GPIO_TEST
    glob_t paths;
    CHECK(!glob("/sys/devices/platform/simtest/gpiochip*/sim_gpio[67]/pull", 0, NULL, &paths));
    CHECK(paths.gl_pathc == 2);
    for (size_t i=0; i<paths.gl_pathc; i++) {
        int line = open(paths.gl_pathv[i], O_WRONLY | O_NOFOLLOW);
        CHECK(line>=0 && write(line, "pull-up\n", 8)==8 && !close(line));
    }
    globfree(&paths);
#endif
    for (int i = 0; i < 50 && access("/dev/vda", R_OK); i++)
        usleep(100000);
    CHECK(!mount("/dev/vda", "/base", "squashfs", MS_RDONLY, NULL));
    CHECK(!mount("tmpfs", "/rw", "tmpfs", 0, NULL));
    CHECK(!mkdir("/rw/upper", 0755) && !mkdir("/rw/work", 0755));
    CHECK(!mount("overlay", "/new", "overlay", 0,
                 "lowerdir=/base,upperdir=/rw/upper,workdir=/rw/work"));
    CHECK(!mount("/base", "/new/rom", NULL, MS_BIND, NULL));
#ifdef TIMER_TEST
    trial();
#endif
    copy("/probe", "/new/etc/rc.d/S99zz-native", 0755);
#ifndef PEER_TRIAL
    copy("/helper", "/new/usr/sbin/rg-abhealth", 0700);
    copy("/signature", "/new/etc/rg500l/abhealth.sig", 0600);
#endif
    /* Stand in for ECM without altering the management policy. */
    struct ifreq req = { .ifr_name = "eth1" };
    strcpy(req.ifr_newname, "usb0");
    fd = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(fd >= 0 && !ioctl(fd, SIOCSIFNAME, &req) && !close(fd));
    CHECK(!chdir("/new") && !chroot("."));
    execl("/sbin/init", "/sbin/init", (char *)NULL);
    CHECK(0);
}
