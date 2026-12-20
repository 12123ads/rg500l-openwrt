// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABMEDIA_H
#define RG_ABMEDIA_H
#include "abmanifest.h"

/* Use only authenticated slots and locked, private ab_verify_open descriptors.
 * All calls return 0 or -1 and leave descriptor offsets unchanged. */
int ab_check_payloads(const struct ab_slot *slot, const struct ab_payloads *files,
                      unsigned index);
int ab_check_template(const struct ab_slot *slot, int template_fd);
/* Full 256 MiB snapshot or MTD character device. Caller checks ECC deltas
 * and excludes concurrent changes. Checks both atomic tables and logical
 * root, not UBIFS contents. */
int ab_check_installed(const struct ab_slot *slot, int fd);
/* Mounted active root only. Skips unused data pages and ordinary UBIFS
 * payloads. Never use for write preflight or as a UBIFS health check. */
int ab_check_active_root(const struct ab_slot *slot, int fd);
/* Call ab_check_payloads first. seed is an absolute private, frozen directory
 * prepared locally by the transaction owner, never extracted from the bundle.
 * output must be absent in a private directory outside seed. digest covers
 * the complete compact output and is valid only on success. */
int ab_materialize(const struct ab_slot *slot, int template_fd, const char *seed,
                   const char *output, char digest[65]);
#endif
