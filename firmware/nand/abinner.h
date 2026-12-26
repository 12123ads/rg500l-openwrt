// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABINNER_H
#define RG_ABINNER_H
#include "abmanifest.h"
#include "abmedia.h"

/* After ab_verify_open and ab_check_payloads, on the same private, locked
 * files. Checks MTK signatures and release bindings without moving offsets.
 * Returns the verified mode (0 direct, 1 MED), or -1 on failure.
 * Link libmbedcrypto, zlib and libfdt (fdt, fdt_ro, fdt_check). */
int ab_inner(const struct ab_release *release, const struct ab_payloads *files,
             unsigned slot);
static inline int ab_inner_pair(const struct ab_release *r, const struct ab_payloads *files)
{
    int mode[2];
    for (unsigned slot = 0; slot < 2; slot++) {
        if (ab_check_payloads(&r->slots[slot], files, slot)) return -1;
        mode[slot] = ab_inner(r, files, slot);
        if (mode[slot] < 0) return -1;
    }
    return mode[0] == mode[1] ? 0 : -1;
}
#endif
