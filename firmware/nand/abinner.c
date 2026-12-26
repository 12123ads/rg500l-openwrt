// SPDX-License-Identifier: GPL-2.0-only
#define _POSIX_C_SOURCE 200809L
#include "abinner.h"
#include "abprofile.h"
#include <libfdt.h>
#include <mbedtls/pk.h>
#include <mbedtls/rsa.h>
#include <mbedtls/sha1.h>
#include <mbedtls/sha256.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

typedef unsigned char byte;
enum { PAGE_SIZE_BOOT = 2048, PEB = 262144, LEB = 253952,
       ROOT_PAIR = 3680, BOOT_PAIR = 3712 };

static int matches(const byte hash[32], const char *hex)
{
    static const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; i++)
        if (hex[2*i] != digits[hash[i] >> 4] || hex[2*i+1] != digits[hash[i]&15])
            return 0;
    return !hex[64];
}

static int digest(const byte *p, size_t n, const char *hex)
{
    byte hash[32];
    return !mbedtls_sha256(p, n, hash, 0) && matches(hash, hex);
}

static int signature(byte *pair, unsigned key, unsigned start, unsigned end)
{
    byte hash[32];
    mbedtls_pk_context pk;
    mbedtls_pk_init(&pk);
    int ok = !mbedtls_pk_parse_public_key(&pk, pair+key, 294) &&
        mbedtls_pk_get_type(&pk) == MBEDTLS_PK_RSA &&
        mbedtls_pk_get_len(&pk) == 256 &&
        !mbedtls_sha256(pair+start, end-start, hash, 0) &&
        !mbedtls_rsa_rsassa_pss_verify_ext(mbedtls_pk_rsa(pk), MBEDTLS_MD_SHA256,
                                           32, hash, MBEDTLS_MD_SHA256, 32, pair+end+77);
    mbedtls_pk_free(&pk);
    return ok;
}

/* Fixed DER profiles from kernel.mtk.certificates. Pin every invariant byte,
 * including both SPKIs, cert1's image-key binding, OIDs, PSS parameters,
 * wrappers, segment order and padding. Mask only the two PSS signatures
 * and the variable BIT STRING digests. No offsets come from untrusted DER. */
static int pair_ok(byte *pair, const byte *payload, size_t size, const byte *header)
{
    const char *pin = header ?
        "b0e7b734e7c4b62811c9096e1ecb40e2470d4d2e5aca5e7ab7d1c69550882598" :
        "8c997ad352e6295e7f8f7a9b0e419b11cacfc2134637741f78405f6ee7ba81f1";
    byte normalized[BOOT_PAIR], hash[32];
    unsigned n = header ? BOOT_PAIR : ROOT_PAIR;
    unsigned end = header ? 3705 : 3674;
    memcpy(normalized, pair, n);
    memset(normalized+2221-256, 0, 256);
    memset(normalized+end-256, 0, 256);
    memset(normalized+3235, 0, 32);
    if (header)
        memset(normalized+3291, 0, 32);
    return digest(normalized, n, pin) &&
        signature(pair, 693, 516, 516+1372) &&
        signature(pair, 2917, 2740, end-256-77) &&
        !mbedtls_sha256(payload, size, hash, 0) && !memcmp(hash, pair+3235, 32) &&
        (!header || (!mbedtls_sha256(header, PAGE_SIZE_BOOT, hash, 0) &&
                     !memcmp(hash, pair+3291, 32)));
}

static uint32_t le32(const byte *p)
{
    return p[0] | p[1]<<8 | p[2]<<16 | (uint32_t)p[3]<<24;
}

static int filled(const byte *p, size_t n, byte value)
{
    while (n--)
        if (*p++ != value)
            return 0;
    return 1;
}

static int root_ok(const struct ab_slot *s, int sig, int media)
{
    byte pair[ROOT_PAIR];
    size_t n = s->root_lebs * LEB;
    if (pread(sig, pair, sizeof(pair), 0) != ROOT_PAIR ||
        !digest(pair, sizeof(pair), s->regions[13].sha256))
        return 0;
    byte *volume = malloc(n);
    if (!volume)
        return 0;
    int ok = 0;
    for (unsigned i = 0; i < s->root_lebs; i++)
        if (pread(media, volume+i*LEB, LEB, (2+i)*PEB + PEB-LEB) != LEB)
            goto out;
    size_t used = le32(volume+40);
    if (memcmp(volume, "hsqs", 4) || le32(volume+44) || used < 96 || used > n)
        goto out;
    size_t page = (used+4095) & ~(size_t)4095;
    ok = filled(volume+used, page-used, 0) && filled(volume+page, n-page, 255) &&
         digest(volume, n, s->root_sha256) &&
         pair_ok(pair, volume, (used+15) & ~(size_t)15, NULL);
out:
    free(volume);
    return ok;
}

static int kernel_ok(byte *stream, unsigned n, const char *expected, int med)
{
    if (n < 18) return 0;
    unsigned size = le32(stream+n-4);
    if (!size || size > (40u<<20)) return 0;
    byte *image = malloc(size);
    if (!image) return 0;
    z_stream z = {.next_in = stream, .avail_in = n, .next_out = image, .avail_out = size};
    int ok = 0;
    if (inflateInit2(&z, 31) == Z_OK) {
        ok = inflate(&z, Z_FINISH) == Z_STREAM_END && !z.avail_in && !z.avail_out;
        ok = inflateEnd(&z) == Z_OK && ok && digest(image, size, expected) &&
             ab_boot_profile(image, size, med);
    }
    free(image);
    return ok;
}

static int properties(const void *dt, int node, const char **keys,
                      const char **values, unsigned count)
{
    unsigned seen = 0;
    int offset;
    if (node < 0)
        return 0;
    fdt_for_each_property_offset(offset, dt, node) {
        const char *name;
        int len;
        const void *p = fdt_getprop_by_offset(dt, offset, &name, &len);
        if (!p || !name)
            return 0;
        unsigned i = 0;
        while (i < count && strcmp(keys[i], name))
            i++;
        if (i == count) {
            if (!strncmp(name, "rg500l,", 7))
                return 0;
            continue;
        }
        size_t n = values[i] ? strlen(values[i])+1 : 0;
        if ((seen & (1u<<i)) || len != (int)n || (n && memcmp(p, values[i], n)))
            return 0;
        seen |= 1u<<i;
    }
    return offset == -FDT_ERR_NOTFOUND && seen == (1u<<count)-1;
}

static int partitions_ok(const void *dt, int nand, unsigned slot)
{
    int parts = fdt_subnode_offset(dt, nand, "partitions");
    if (parts < 0 || fdt_node_check_compatible(dt, parts, "fixed-partitions"))
        return 0;
    const char *cells[] = {"#address-cells", "#size-cells"};
    for (unsigned i = 0; i < 2; i++) {
        int len;
        const fdt32_t *p = fdt_getprop(dt, parts, cells[i], &len);
        if (!p || len != 4 || fdt32_ld(p) != 1)
            return 0;
    }
    /* SHA256 of the 50 ordered AB256 labels (including NUL) and BE reg pairs. */
    byte geometry[4096];
    size_t used = 0;
    unsigned i = 0;
    int node;
    fdt_for_each_subnode(node, dt, parts) {
        int offset;
        unsigned seen = 0;
        int writable = 0;
        if (i >= 50 || fdt_first_subnode(dt, node) != -FDT_ERR_NOTFOUND)
            return 0;
        fdt_for_each_property_offset(offset, dt, node) {
            int len;
            const char *name;
            const void *p = fdt_getprop_by_offset(dt, offset, &name, &len);
            if (!p || !name)
                return 0;
            if (!strcmp(name, "label") && !seen && len > 1 && len <= 64 &&
                memchr(p, 0, len) == (const byte *)p + len - 1) {
                seen = 1;
                writable = ab_partition_writable(i, p, slot);
            } else if (!strcmp(name, "reg") && seen == 1 && len == 8) {
                char unit[32];
                snprintf(unit, sizeof(unit), "partition@%x", fdt32_ld(p));
                const char *actual = fdt_get_name(dt, node, NULL);
                if (!actual || strcmp(actual, unit))
                    return 0;
                seen = 2;
            } else if (!strcmp(name, "read-only") && seen == 2 && !len)
                seen = 3;
            else
                return 0;
            memcpy(geometry + used, p, len);
            used += len;
        }
        if (offset != -FDT_ERR_NOTFOUND || seen != (writable ? 2u : 3u))
            return 0;
        i++;
    }
    return node == -FDT_ERR_NOTFOUND && i == 50 && digest(geometry, used,
        "ec5c509c8636e6071b7d9d1c8cc4c8815e3fb845ff4e121b11dc24674ed40499");
}

/* LK provides the slot. Early PID 1 owns UBI attachment and the boot handoff. */
static int bootargs_ok(const void *dt, int chosen, int med)
{
    int len;
    const char *arg = fdt_getprop(dt, chosen, "bootargs", &len);
    if (!arg || len < 1 || memchr(arg, 0, len) != arg + len - 1)
        return 0;
    unsigned panic = 0;
    while (*arg) {
        arg += strspn(arg, " \t");
        size_t n = strcspn(arg, " \t");
        static const char *const forbidden[] = {
            "ubi.", "rgtest=", "mtdparts=", "init=", "rdinit=", "bootslot="
        };
        for (unsigned i = 0; i < sizeof(forbidden)/sizeof(*forbidden); i++) {
            size_t prefix = strlen(forbidden[i]);
            if (n >= prefix && !memcmp(arg, forbidden[i], prefix))
                return 0;
        }
        if (med && n >= 6 && !memcmp(arg, "panic=", 6)) {
            if (panic++ || n != 7 || arg[6] != '8')
                return 0;
        }
        arg += n;
    }
    return !med || panic == 1;
}

static int tree_ok(const void *dt, unsigned size, const struct ab_release *release, unsigned slot, int *transport)
{
    const struct ab_slot *s = &release->slots[slot];
    if (size < sizeof(struct fdt_header) || fdt_check_full(dt, size) ||
        fdt_totalsize(dt) != size || fdt_node_check_compatible(dt, 0, "cyber,rg500l-eu-aa"))
        return 0;
    const char *keys[] = {"rg500l,action", "rg500l,kernel-sha256", "rg500l,root-sha256",
                          "rg500l,root-lebs", "rg500l,data-lebs",
                          "rg500l,release", "rg500l,preinit-sha256", "rg500l,med-resident"};
    char r[12], d[12], identity[64];
    snprintf(identity, sizeof(identity), "%u\n%s\n%c\n", release->serial, release->batch,
             slot ? 'b' : 'a');
    snprintf(r, sizeof(r), "%u", s->root_lebs);
    snprintf(d, sizeof(d), "%u", s->data_lebs);
    const char *values[] = {slot ? "ab-b" : "ab-a", s->kernel, s->root_sha256, r, d,
                            identity, s->preinit, NULL};
    const char *selector = slot ? "rg500l,ab-b" : "rg500l,ab-a", *empty = NULL;
    int nand = fdt_path_offset(dt, "/nfi@11005000/nand@0");
    int chosen = fdt_path_offset(dt, "/chosen"), len;
    fdt_getprop(dt, chosen, keys[7], &len);
    if (len != 0 && len != -FDT_ERR_NOTFOUND)
        return 0;
    int med = len == 0;
    /* Signed releases through 39 have fixed transport profiles. */
    if (release->serial <= 39 && med != (release->serial == 39))
        return 0;
    *transport = med;
    return bootargs_ok(dt, chosen, med) && properties(dt, chosen, keys, values, med ? 8 : 7) &&
        properties(dt, nand, &selector, &empty, 1) && partitions_ok(dt, nand, slot);
}

/* Recreate kernel.pack.unsigned on the little-endian ARM64 target. */
static int boot_ok(byte *boot, unsigned size, const struct ab_release *release, unsigned slot, int *transport)
{
    const struct ab_slot *s = &release->slots[slot];
    unsigned k = le32(boot+8), t = le32(boot+1648);
    if (!k || k > size || t < 64 || t > size)
        return 0;
    unsigned kp = (k+2047)&~2047u, tp = (t+2047)&~2047u;
    if (2048+kp+tp+BOOT_PAIR != size)
        return 0;
    byte *stream = boot+2048, *table = stream+kp;
    if (!filled(stream+k, kp-k, 0) || !filled(table+t, tp-t, 0) ||
        !pair_ok(table+tp, stream, kp+tp, boot))
        return 0;
    uint32_t fields[] = {0xd7b7ab1e, t, 32, 32, 1, 32, 2048, 0, t-64, 64, 0,0,0,0,0,0};
    for (unsigned i = 0; i < 16; i++)
        if (fdt32_ld((const fdt32_t *)(table+4*i)) != fields[i])
            return 0;
    byte header[2048] = "ANDROID!";
    uint32_t params[] = {k, 0x40080000, 0, 0x41000000, 0, 0x40f00000,
                         0x42f00000, 2048, 2, 0x20000};
    uint32_t extra[] = {1660, t, 0x41f00000, 0};
    memcpy(header+8, params, sizeof(params));
    strcpy((char *)header+48, "mt6890");
    strcpy((char *)header+64, "bootopt=64S3,32N2,64N2 ");
    memcpy(header+1644, extra, sizeof(extra));
    uint32_t lengths[] = {k, 0, 0, 0};
    mbedtls_sha1_context ctx;
    mbedtls_sha1_init(&ctx);
    int rc = mbedtls_sha1_starts(&ctx) || mbedtls_sha1_update(&ctx, stream, k) ||
        mbedtls_sha1_update(&ctx, (byte *)lengths, sizeof(lengths)) ||
        mbedtls_sha1_update(&ctx, table, t) || mbedtls_sha1_update(&ctx, (byte *)&t, 4) ||
        mbedtls_sha1_finish(&ctx, header+576);
    mbedtls_sha1_free(&ctx);
    return !rc && !memcmp(header, boot, sizeof(header)) &&
        tree_ok(table+64, t-64, release, slot, transport) && kernel_ok(stream, k, s->kernel, *transport);
}

int ab_inner(const struct ab_release *release, const struct ab_payloads *files, unsigned slot)
{
    if (!release || !files || slot > 1)
        return -1;
    const struct ab_slot *s = &release->slots[slot];
    const int *fd = files->fd[slot];
    unsigned size = s->regions[12].length;
    if (s->root_lebs < 24 || s->root_lebs > 32 || s->data_lebs != 940-s->root_lebs ||
        size <= 2048+BOOT_PAIR || size >= (32u<<20) || s->regions[13].length != ROOT_PAIR)
        return -1;
    for (unsigned i = 12; i <= 14; i++) {
        struct stat st;
        if (s->regions[i].mtd != 27+slot*13+i-12 || fstat(fd[i], &st) ||
            !S_ISREG(st.st_mode) || st.st_size != s->regions[i].length)
            return -1;
    }
    if (!root_ok(s, fd[13], fd[14]))
        return -1;
    byte *boot = malloc(size);
    if (!boot)
        return -1;
    int med = 0;
    int ok = pread(fd[12], boot, size, 0) == (ssize_t)size &&
        digest(boot, size, s->regions[12].sha256) && boot_ok(boot, size, release, slot, &med);
    free(boot);
    return ok ? med : -1;
}
