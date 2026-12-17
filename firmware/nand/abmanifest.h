#ifndef RG_ABMANIFEST_H
#define RG_ABMANIFEST_H

#include <stddef.h>

struct ab_region {
    unsigned mtd, offset, capacity, length;
    char name[32], label[32], sha256[65];
};

struct ab_slot {
    char kernel[65], preinit[65], root_sha256[65];
    unsigned root_lebs, data_lebs;
    struct ab_region regions[16];
};

struct ab_release {
    unsigned serial;
    char batch[33], manifest_sha256[65];
    struct ab_slot slots[2];
};

/* All return 0 on success, -1 on failure. Outputs are valid only on success.
 * Compile with generated abparts.h defining ab_expected[2][16] and link
 * libmbedcrypto. Supply the trusted ROM public key independently of dir.
 * Keep the tree private and locked through use. Descriptors survive renames
 * but do not prevent in-place writes. Boot, UBI, expected batch, rollback and
 * transaction checks belong to the caller. */
int ab_verify(const char *dir, const char *public_key, struct ab_release *out);
/* previous contains exactly manifest.json and manifest.sig, no payloads. */
int ab_verify_manifest(const char *dir, const char *public_key, struct ab_release *out);
/* Same indices as slots[i].regions[j]. Pinned regions have fd -1.
 * On success the caller owns all six read-only CLOEXEC descriptors at offset
 * zero and must call ab_close_payloads before reuse. Failure leaves both
 * outputs untouched and transfers no ownership. */
struct ab_payloads {
    int fd[2][16];
};
int ab_verify_open(const char *dir, const char *public_key, struct ab_release *out,
                   struct ab_payloads *payloads);
void ab_close_payloads(struct ab_payloads *payloads);
/* Hash exactly size bytes starting at offset zero without moving fd. */
int ab_sha256_fd(int fd, size_t size, char out[65]);

#endif
