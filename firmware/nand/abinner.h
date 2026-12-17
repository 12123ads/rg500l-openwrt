// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABINNER_H
#define RG_ABINNER_H
#include "abmanifest.h"

/* After ab_verify_open and ab_check_payloads, on the same private, locked
 * files. Checks MTK signatures and release bindings without moving offsets.
 * Link libmbedcrypto, zlib and libfdt (fdt, fdt_ro, fdt_check). */
int ab_inner(const struct ab_release *release, const struct ab_payloads *files,
             unsigned slot);
#endif
