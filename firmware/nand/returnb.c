// SPDX-License-Identifier: GPL-2.0-only
/* One transition on the accepted first resident boot. The host independently
 * checks the signed preinit digest, legacy evidence and saved configuration.
 * No reboot, repair, slot argument or caller-supplied control data. */
#define _GNU_SOURCE
#include <string.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048 };
typedef unsigned char image_t[COPIES][BLOCK];

static int eligible(const image_t image)
{
    static const unsigned char before[] = {
        0, 'A', 'B', '0', 255, 255, 255, 255, 15, 1, 1, 0, 14, 0, 1, 0
    };

    for (int i = 0; i < COPIES; i++)
        if (memcmp(image[i] + HEADER, before, sizeof(before)))
            return 0;
    return 1;
}

static void exchange_priority(unsigned char block[BLOCK])
{
    unsigned char *slot = block + HEADER + 8;
    unsigned char a = slot[0];

    slot[0] = slot[4];
    slot[4] = a;
}

#ifndef RETURNB_POLICY_ONLY
#define INITIAL_KEY "914c73058fea44a6a4999706471fb8f03374978680194813e1b4bfbe1a4ddf04"
#define STARTED "/tmp/rg500l-returnb-started"
#define PREINIT "/rom/lib/preinit/01_rg500l_trial"
#define PREINIT_SIZE 2155
#define BOOT_STATE() absent("/tmp/rg500l-resident-state")
#define MUTATE_SLOT exchange_priority
#define SLOT_TAG "RG-RETURNB"
#include "slotio.h"

/* Preserve the original error line numbers in this pinned executable. */
#line 239
static void maintain(int swap)
{
    static image_t image;
    int fd = open_misc(O_RDONLY);

    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, image[i], BLOCK, i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd) && eligible(image));
    if (!swap)
        return;

    /* Never remove this interlock, including on success. The host also
     * needs a durable one-shot record because /tmp disappears at reboot. */
    int mark = open(STARTED, O_WRONLY | O_CREAT | O_EXCL | SAFE, 0600);
    CHECK(mark >= 0 && !close(mark));
    for (int i = COPIES - 1; i >= 0; i--)
        commit_block(i, image);
}

int main(int argc, char **argv)
{
    CHECK(argc == 3 && geteuid() == 0);
    int swap = !strcmp(argv[2], "--swap-priorities");
    CHECK(swap || !strcmp(argv[2], "--check"));
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    int lock = lock_slot();
    check_boot(argv[1]);
    maintain(swap);
    CHECK(!close(lock));
    puts(swap ? "RG-RETURNB swapped" : "RG-RETURNB checked");
    return 0;
}
#endif
