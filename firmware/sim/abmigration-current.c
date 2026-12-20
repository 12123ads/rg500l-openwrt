// SPDX-License-Identifier: GPL-2.0-only
#define main verify_package
#include "abverify.c"
#undef main
#include "abtxn.h"

/* Hold the verified target manifest, configuration and boot identities fixed.
 * Compare the source's two possible trial records using the actual importer. */
static int check_seed(const char *dir)
{
    struct ab_release r;
    if (ab_verify_cached_manifest(dir, "/rom/etc/rg500l/maintenance.pub", &r) ||
        r.serial != 10 || r.version != 2)
        return 2;
    struct ab_txn t = {.serial = r.serial, .phase = "pending", .purpose = "upgrade",
                       .boot_id = "00000000-0000-4000-8000-000000000001"};
    const char *boot = "00000000-0000-4000-8000-000000000002";
    strcpy(t.batch, r.batch);
    strcpy(t.manifest_sha256, r.manifest_sha256);
    memset(t.config_sha256, 'c', 64);
    for (int b = 0; b < 2; b++) {
        t.source = b ? 'a' : 'b';
        t.target = b ? 'b' : 'a';
        const char *live = b ? "0e0001000f060000" : "0f0600000e000100";
        strcpy(t.control, b ? "0e0001000f050000" : "0f0500000e000100");
        if (ab_seed_mode(&t, &r, t.target, boot, live, 0))
            return 1;
        strcpy(t.control, b ? "0e0001000f030000" : "0f0300000e000100");
        const char *mode = ab_seed_mode(&t, &r, t.target, boot, live, 0);
        if (!mode || strcmp(mode, "keep"))
            return 1;
        live = b ? "0e0001000f040000" : "0f0400000e000100";
        mode = ab_seed_mode(&t, &r, t.target, boot, live, 0);
        if (!mode || strcmp(mode, "keep"))
            return 1;
    }
    puts("ABMIGRATION v2 seed importer rejected v1 05 and accepted v2 03 on A/B");
    return 0;
}

int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "check-seed"))
        return check_seed(argv[2]);
    return verify_package(argc, argv);
}
