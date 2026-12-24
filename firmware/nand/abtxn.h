// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABTXN_H
#define RG_ABTXN_H
#include "abmanifest.h"

#define AB_RESET_SHA256 "560cfb16a87e0e938208c0a072d5f837ffdf842feed4de3c34fd6069a30d3522"


/* A transaction must always be checked against the live controller and the
 * signed inputs. It is never, by itself, permission to erase a partition. */
struct ab_txn {
    unsigned serial;
    char batch[33], boot_id[37], config_sha256[65], manifest_sha256[65], control[17];
    char purpose[16], phase[16], source, target;
};
int ab_txn_read(const char *directory, struct ab_txn *out);
int ab_txn_write(const char *directory, const struct ab_txn *txn);
int ab_uuid(const char *s);
int ab_txn_matches(const struct ab_txn *txn, const struct ab_release *release);
/* Validate the normal (no preloader update) factory controller layout. */
int ab_factory_slots(const char *control,char active);
int ab_factory_seed(const struct ab_txn *txn);
/* Return "keep" or NULL for a provisioned target. The caller verifies
 * the active slot, kernel, controller copies and release first. */
const char *ab_seed_mode(const struct ab_txn *txn, const struct ab_release *current,
                         char active, const char *boot_id, const char *control);
#endif
