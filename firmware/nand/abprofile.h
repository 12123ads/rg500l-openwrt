// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABPROFILE_H
#define RG_ABPROFILE_H

/* Check the transport of the signed ARM64 Image and its embedded PID 1. */
int ab_boot_profile(const unsigned char *image, unsigned size, int med);
#endif
