// SPDX-License-Identifier: GPL-2.0-only
/* Authenticate an entire private release before any maintenance begins. */
#include "abmanifest.h"
#include "abinner.h"
#include "abmedia.h"
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv)
{
    struct ab_release r;
    struct ab_payloads inputs;
    /* Offline verifier under qemu-aarch64. No write mode or MTD access. */
    if (argc != 4 || ab_verify_open(argv[1], argv[3], &r, &inputs))
        return 1;
    int error = strcmp(argv[2], r.manifest_sha256) || ab_inner_pair(&r, &inputs);
    ab_close_payloads(&inputs);
    if (error)
        return 1;
    printf("AB256 verified %u %s %s\n", r.serial, r.batch, r.manifest_sha256);
    return 0;
}
