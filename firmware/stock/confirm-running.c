// SPDX-License-Identifier: GPL-2.0-only
/* Explicit administrator confirmation after the trial deadline. This is a
 * separate maintenance binary: the installed trial image stays unchanged. */
#define main stock_trial_entry
#include "trial.c"
#undef main

int main(int argc, char **argv)
{
    static image_t before, current;
    char boot[37], later[37];
    unsigned root_lebs, data_lebs, later_root, later_data;
#ifndef TRIAL_TEST
    CHECK(geteuid() == 0);
#endif
    CHECK(argc == 3 && !strcmp(argv[1], "--confirm-running") && stock_boot_valid(argv[2]));
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    umask(077);
    int lock = stock_lock(5);
    CHECK(lock >= 0);
    stock_read_misc(before);
    stock_control(before, stock_fallback);
    stock_bindings(&root_lebs, &data_lebs, boot);
    CHECK(stock_fs_state == '2' && stock_boot_complete(boot));
    CHECK(!memcmp(boot, argv[2], 36) && stock_uptime() >= STOCK_TRIAL_SECONDS);

    stock_read_misc(current);
    stock_control(current, stock_fallback);
    CHECK(!memcmp(before, current, sizeof(before)));
    stock_bindings(&later_root, &later_data, later);
    CHECK(stock_fs_state == '2' && stock_boot_complete(later));
    CHECK(root_lebs == later_root && data_lebs == later_data && !memcmp(boot, later, 36));
    CHECK(stock_uptime() >= STOCK_TRIAL_SECONDS);
    stock_write_control(current, stock_confirmed, "RG-STOCKTRIAL running A confirmed");
    CHECK(!close(lock));
    return 0;
}
