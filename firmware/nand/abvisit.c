// SPDX-License-Identifier: GPL-2.0-only
/* Visit the original B for diagnostics. Both slots must already be
 * successful. The host authenticates both full boots and both roots first.
 * No trial, arbitrary control bytes, firmware writer or reboot here. */
#define _GNU_SOURCE
#include <string.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048 };
typedef unsigned char image_t[COPIES][BLOCK];

static int visit_ok(const image_t data, int returning)
{
    const unsigned char *h = data[0] + HEADER;
    static const unsigned char magic[] = {0,'A','B','0',255,255,255,255};

    if (memcmp(h, magic, 8) || h[8] != (returning ? 14 : 15) ||
        h[9] || h[10] != 1 || h[11] || h[12] != (returning ? 15 : 14) ||
        h[13] > (returning ? 1 : 0) || h[14] != 1 || h[15])
        return 0;
    for (int i = 1; i < COPIES; i++)
        if (memcmp(data[i]+HEADER, h, 32))
            return 0;
    return 1;
}

static void exchange_confirmed(unsigned char block[BLOCK])
{
    unsigned char *h = block + HEADER;
    unsigned char priority = h[8];

    h[8] = h[12];
    h[12] = priority;
    /* B completed its one normal counted boot. Restore B's zero budget
     * usage before the signed resident A preinit evaluates its peer. */
    h[13] = 0;
}

#ifndef VISIT_POLICY_ONLY
#include <stddef.h>
#include "abrefs.h"
#define PREINIT "/rom/lib/preinit/02_default_set_state"
#define PREINIT_SIZE 2331
#define STARTED "/tmp/rg500l-visit-started"
#define SLOT_TAG "RG-VISIT"
#define BOOT_STATE() TEXT("/tmp/rg500l-resident-state", "confirmed")
#define MUTATE_SLOT exchange_confirmed
#include "slotio.h"
#include <sys/utsname.h>

static void original_b(const char *id)
{
    char line[38], cmd[4096];
    struct timespec up;
    struct utsname u;
    int b = 0, root = 0;

    CHECK(!uname(&u) && !strcmp(u.release, "5.15.150"));
    CHECK(strlen(id) == 36 && strspn(id, "0123456789abcdef-") == 36);
    snprintf(line, sizeof(line), "%s\n", id);
    expect("/proc/sys/kernel/random/boot_id", line, 37);
    CHECK(!clock_gettime(CLOCK_BOOTTIME, &up) && up.tv_sec > 300);
    CHECK(!access("/tmp/rg500l-boot-complete", F_OK));
    int fd = open("/proc/cmdline", O_RDONLY | SAFE);
    CHECK(fd >= 0);
    ssize_t n = read(fd, cmd, sizeof(cmd));
    CHECK(n > 0 && n < (ssize_t)sizeof(cmd) && cmd[n-1] == '\n' && !close(fd));
    cmd[n-1] = 0;
    for (char *p = strtok(cmd, " \t"); p; p = strtok(NULL, " \t")) {
        if (!strncmp(p, "bootslot=", 9)) {
            CHECK(!strcmp(p, "bootslot=b"));
            b++;
        }
        if (!strncmp(p, "ubi.mtd=", 8)) {
            CHECK(!strcmp(p, "ubi.mtd=42"));
            root++;
        }
    }
    CHECK(b == 1 && root == 1);
    TEXT("/sys/class/ubi/ubi0/mtd_num", "42");
    TEXT("/sys/class/ubi/ubi0_0/name", "rootfs");
    TEXT("/sys/class/ubi/ubi0_1/name", "rootfs_data");
    TEXT("/sys/class/ubi/ubi0_0/reserved_ebs", "123");
    TEXT("/sys/class/ubi/ubi0_1/reserved_ebs", "889");
}

/* Only the fixed shared misc partition, and only while holding SLOT_LOCK.
 * Verify all the bytes of the expected control image supplied by the host by
 * SHA-256, never take the contents to be written as input. */
#include <mbedtls/sha256.h>
static void visit(int returning, int write_control, const char *expected)
{
    static image_t data;
    unsigned char digest[32];
    char hex[65];
    int fd = open_misc(O_RDONLY);

    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, data[i], BLOCK, i*BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd) && visit_ok(data, returning));
    CHECK(!mbedtls_sha256((unsigned char *)data, sizeof(data), digest, 0));
    for (int i = 0; i < 32; i++)
        snprintf(hex+2*i, 3, "%02x", digest[i]);
    CHECK(!strcmp(expected, hex));
    if (!write_control)
        return;
    int mark = open(STARTED, O_WRONLY|O_CREAT|O_EXCL|SAFE, 0600);
    CHECK(mark >= 0 && !close(mark));
    CHECK(signal(SIGINT, SIG_IGN) != SIG_ERR && signal(SIGTERM, SIG_IGN) != SIG_ERR);
    for (int i = COPIES-1; i >= 0; i--)
        commit_block(i, data);
}

int main(int argc, char **argv)
{
    CHECK(argc == 5 && geteuid() == 0);
    int returning = !strcmp(argv[2],"from-b");
    CHECK(returning || !strcmp(argv[2],"from-a"));
    int commit = !strcmp(argv[4],"--exchange-confirmed");
    CHECK(commit || !strcmp(argv[4],"--check"));
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    if (returning) {
        original_b(argv[1]);
        int fd = open(SLOT_LOCK, O_CREAT|O_RDONLY|SAFE, 0600);
        CHECK(fd >= 0 && !close(fd));
    }
    int lock = lock_slot();
    absent("/tmp/rg500l-upgrade");
    absent("/tmp/rg500l-full");
    absent("/tmp/rg500l-returnb-started");
    absent("/tmp/rg500l-download-started");
    absent("/tmp/sysupgrade");
    absent("/tmp/sysupgrade.tgz");
    if (returning)
        original_b(argv[1]);
    else {
        check_boot(argv[1]);
        TEXT("/rom/etc/rg500l/model", "cellular\ngeneric\n6");
        expect("/tmp/rg500l/management-ready", "", 0);
        TEXT("/sys/class/ubi/ubi0_1/corrupted", "0");
    }
    visit(returning, commit, argv[3]);
    CHECK(!close(lock));
    puts(commit ? "RG-VISIT exchanged" : "RG-VISIT checked");
    return 0;
}
#endif
