#ifndef RG_ABMANIFEST_H
#define RG_ABMANIFEST_H

#include <stddef.h>
#include <string.h>

enum ab_kind { AB_PINNED, AB_SYSTEM, AB_PAYLOAD, AB_CLONE };

struct ab_region {
    unsigned mtd, offset, capacity, length;
    /* At most 92 filename bytes after "payload/" in a USTAR name. */
    char name[93], label[32], sha256[65];
    enum ab_kind kind;
    const char *pattern; /* local 013424 OTA filename rule for this pair */
};

struct ab_slot {
    char kernel[65], preinit[65], root_sha256[65];
    unsigned root_lebs, data_lebs;
    struct ab_region regions[16];
};

#define AB_VENDOR_LIMIT 4096

struct ab_release {
    unsigned serial, version, vendor_length;
    char batch[33], manifest_sha256[65];
    char endc[64], vendor_sha256[65];
    struct ab_slot slots[2];
};

static inline unsigned ab_full_mask(const struct ab_release *r)
{
    return r->version == 2 ? 0xffffu : 0x7000u;
}

/* Expected boot-time MTD flags on the pinned AB256 map. UBI needs the active
 * rootfs writable. The raw OTA writer separately checks its destination slot. */
static inline int ab_partition_writable(unsigned mtd, const char *label, unsigned slot,
                                        unsigned serial, int rollback)
{
    if (mtd == 3 || mtd == (slot ? 42u : 29u))
        return 1;
    if (rollback)
        return 0;
    if (serial < 10)
        return slot ? (mtd >= 27 && mtd <= 29) : (mtd >= 40 && mtd <= 42);
    size_t len = strlen(label);
    return len >= 2 && label[len-2] == '_' && label[len-1] == (slot ? 'a' : 'b');
}

/* All return 0 on success, -1 on failure. Outputs are valid only on success.
 * Compile with generated abparts.h defining ab_expected[2][16] and link
 * libmbedcrypto. Supply the trusted ROM public key independently of dir.
 * Keep the tree private and locked through use. Descriptors survive renames
 * but do not prevent in-place writes. Boot, UBI, expected batch, rollback and
 * transaction checks belong to the caller. */
int ab_verify(const char *dir, const char *public_key, struct ab_release *out);
/* previous contains exactly manifest.json and manifest.sig, no payloads. */
int ab_verify_manifest(const char *dir, const char *public_key, struct ab_release *out);
/* Boot identity only. Cached payloads remain untrusted until ab_load. */
int ab_verify_cached_manifest(const char *dir, const char *public_key, struct ab_release *out);
/* Same indices as slots[i].regions[j]. Clone and pinned rows have fd -1.
 * System files belong to their slot; each shared payload is opened for both
 * slots. On success the caller owns every nonnegative read-only CLOEXEC fd
 * at offset zero. Failure leaves both outputs untouched. */
struct ab_payloads {
    int fd[2][16];
};
int ab_verify_open(const char *dir, const char *public_key, struct ab_release *out,
                   struct ab_payloads *payloads);
void ab_close_payloads(struct ab_payloads *payloads);
/* Hash exactly size bytes starting at offset zero without moving fd. */
int ab_sha256_fd(int fd, size_t size, char out[65]);

#endif
