// SPDX-License-Identifier: GPL-2.0-only
/* Included only by verify.c after release authentication. */
#include <mbedtls/sha1.h>
#include <mbedtls/sha256.h>
#include <zlib.h>

#define LK(x) RG_CHECK((x), "boot")
#define LK_PAGE 2048U
#define LK_MAX (40U << 20)

static void lk_hex(char out[65], const unsigned char *hash)
{
    for (unsigned i = 0; i < 32; i++) {
        out[2*i] = RG_HEX[hash[i] >> 4];
        out[2*i+1] = RG_HEX[hash[i] & 15];
    }
    out[64] = 0;
}

/* Pin the two board templates, including DER structure, public keys,
 * segment order and all padding. kernel.mtk.check_pair verifies PSS on
 * the host. Only the PSS signatures and bound hashes vary per release. */
static void lk_pair(unsigned char *pair, const char *payload, const char *header)
{
    const char *phase = header ? "boot" : "root";
    const char *expected = header ?
        "b0e7b734e7c4b62811c9096e1ecb40e2470d4d2e5aca5e7ab7d1c69550882598" :
        "8c997ad352e6295e7f8f7a9b0e419b11cacfc2134637741f78405f6ee7ba81f1";
    unsigned char hash[32];
    char hex[65];

    lk_hex(hex, pair + 3235);
    RG_CHECK(!strcmp(hex, payload), phase);
    memset(pair + 3235, 0, 32);
    if (header) {
        lk_hex(hex, pair + 3291);
        LK(!strcmp(hex, header));
        memset(pair + 3291, 0, 32);
    }
    for (unsigned i = 0; i < 2; i++) {
        unsigned end = i == 0 ? 2221 : (header ? 3705 : 3674);
        unsigned char *sig = pair + end - 256;
        RG_CHECK(memcmp(sig, (unsigned char[256]){0}, 256), phase);
        memset(sig, 0, 256);
    }
    RG_CHECK(!mbedtls_sha256(pair, header ? 3712 : 3680, hash, 0), phase);
    lk_hex(hex, hash);
    RG_CHECK(!strcmp(hex, expected), phase);
}

static void lk_tree(const unsigned char *p, size_t n, const char *kernel,
                    const char *root, unsigned r, unsigned d)
{
    char rs[16], ds[16];
    const char *names[] = {"rg500l,action", "rg500l,kernel-sha256",
        "rg500l,layout-sha256", "rg500l,root-sha256", "rg500l,root-lebs",
        "rg500l,data-lebs"};
    const char *values[] = {"aonly", kernel, RG_LAYOUT, root, rs, ds};
    unsigned depth = 0, seen = 0, chosen = 0, nand = 0, flag = 0, top = 0;
    int nfi = 0, in_nand = 0, in_chosen = 0;
#ifdef RG_MODEL_PROFILE
    unsigned compatible = 0;
#endif

    snprintf(rs, sizeof(rs), "%u", r);
    snprintf(ds, sizeof(ds), "%u", d);
    LK(n >= 40 && be32(p) == 0xd00dfeed && be32(p+4) == n &&
       be32(p+20) == 17);
    size_t pos = be32(p+8), strings = be32(p+12), len = be32(p+32);
    size_t end = pos + be32(p+36);
    LK(pos >= 40 && !(pos % 4) && end <= strings && strings + len <= n);
    while (pos + 4 <= end) {
        unsigned token = be32(p+pos);
        pos += 4;
        if (token == 1) {
            const char *name = (const char *)p + pos;
            size_t size = strnlen(name, end-pos);
            LK(size < end-pos && depth < 64);
            pos = (pos + size + 4) & ~(size_t)3;
            depth++;
            if (depth == 1)
                LK(!size && !top++);
            if (depth == 2) {
                in_chosen = !strcmp(name, "chosen");
                chosen += in_chosen;
                nfi = !strcmp(name, "nfi@11005000");
            }
            if (depth == 3) {
                in_nand = nfi && !strcmp(name, "nand@0");
                nand += in_nand;
            }
        } else if (token == 2) {
            LK(depth);
            depth--;
        } else if (token == 3) {
            LK(depth && pos + 8 <= end);
            size_t size = be32(p+pos), off = be32(p+pos+4);
            pos += 8;
            LK(size <= end-pos && off < len &&
               memchr(p+strings+off, 0, len-off));
            const char *name = (const char *)p + strings + off;
#ifdef RG_MODEL_PROFILE
            if (depth == 1 && !strcmp(name, "compatible"))
                LK(!compatible++ && size >= sizeof(RG_BOARD) &&
                   !memcmp(p+pos, RG_BOARD, sizeof(RG_BOARD)));
#endif
            if (depth == 2 && in_chosen) {
                for (unsigned i = 0; i < sizeof(names)/sizeof(*names); i++) {
                    if (strcmp(name, names[i]))
                        continue;
                    LK(!(seen & (1U << i)) && size == strlen(values[i])+1 &&
                       !memcmp(p+pos, values[i], size));
                    seen |= 1U << i;
                }
            }
            if (!strcmp(name, "rg500l,aonly")) {
                LK(depth == 3 && in_nand && !size);
                flag++;
            }
            pos = (pos + size + 3) & ~(size_t)3;
        } else if (token != 4) {
            LK(token == 9 && pos == end && !depth && chosen == 1 &&
               nand == 1 && flag == 1 && seen == 63);
#ifdef RG_MODEL_PROFILE
            LK(compatible == 1);
#endif
            return;
        }
    }
    rg_fail("boot");
}

static void lk_kernel(int fd, off_t start, size_t size, char hex[65],
                      mbedtls_sha1_context *id)
{
    z_stream z = {0};
    mbedtls_sha256_context ctx;
    unsigned char hash[32], head[64];
    int status;

    mbedtls_sha256_init(&ctx);
    LK(!mbedtls_sha256_starts(&ctx, 0));
    LK(inflateInit2(&z, 31) == Z_OK);
    do {
        if (!z.avail_in && z.total_in < size) {
            size_t chunk = size - z.total_in;
            if (chunk > sizeof(io))
                chunk = sizeof(io);
            read_at(fd, io, chunk, start + z.total_in, "boot");
            LK(!mbedtls_sha1_update(id, io, chunk));
            z.next_in = io;
            z.avail_in = chunk;
        }
        z.next_out = io2;
        z.avail_out = sizeof(io2);
        size_t before = z.total_out;
        status = inflate(&z, Z_NO_FLUSH);
        size_t got = z.total_out - before;
        LK((status == Z_OK || status == Z_STREAM_END) && z.total_out <= LK_MAX);
        if (before < sizeof(head))
            memcpy(head+before, io2, got < sizeof(head)-before ? got : sizeof(head)-before);
        LK(!mbedtls_sha256_update(&ctx, io2, got));
    } while (status != Z_STREAM_END);
    LK(z.total_in == size && z.total_out >= sizeof(head) &&
       !memcmp(head+56, RG_IMAGE_MAGIC, 4) && !le64(head+8) &&
       le64(head+16) >= z.total_out && le64(head+16) <= LK_MAX &&
       (head[24] & 7) == 2);
    LK(inflateEnd(&z) == Z_OK && !mbedtls_sha256_finish(&ctx, hash));
    mbedtls_sha256_free(&ctx);
    lk_hex(hex, hash);
}

static void lk_boot(int fd, const struct members *m, char kernel[65],
                    const char *root, unsigned r, unsigned d)
{
    unsigned char hdr[LK_PAGE], expected[LK_PAGE] = "ANDROID!", pair[3712];
    char payload[65], header[65];
    mbedtls_sha1_context id;
    off_t start = m->boot_off;
    LK(m->boot_len > LK_PAGE + sizeof(pair));
    read_at(fd, hdr, sizeof(hdr), start, "boot");
    size_t k = (uint32_t)le64(hdr+8), t = (uint32_t)le64(hdr+1648);
    size_t kp = (k+2047)/2048*2048, tp = (t+2047)/2048*2048;
    LK(k && t >= 104 && t <= (1U << 20) &&
       LK_PAGE + kp + tp + sizeof(pair) == m->boot_len);
    rg_hash(fd, start, LK_PAGE, 0, header);
    start += LK_PAGE;
    rg_hash(fd, start, kp+tp, 0, payload);
    read_at(fd, pair, sizeof(pair), start+kp+tp, "boot");
    lk_pair(pair, payload, header);

    /* Reconstruct pack.unsigned byte for byte on little-endian MT6890. */
    uint32_t fields[] = {k, 0x40080000, 0, 0x41000000, 0, 0x40f00000,
                         0x42f00000, LK_PAGE, 2, 0x20000};
    uint32_t tail[] = {1660, t, 0x41f00000, 0};
    memcpy(expected+8, fields, sizeof(fields));
    strcpy((char *)expected+48, "mt6890");
    strcpy((char *)expected+64, "bootopt=64S3,32N2,64N2 ");
    memcpy(expected+1644, tail, sizeof(tail));
    mbedtls_sha1_init(&id);
    LK(!mbedtls_sha1_starts(&id));
    lk_kernel(fd, start, k, kernel, &id);
    uint32_t lengths[] = {k, 0, 0, 0};
    LK(!mbedtls_sha1_update(&id, (unsigned char *)lengths, sizeof(lengths)));
    read_at(fd, io, kp-k, start+k, "boot");
    LK(!memcmp(io, (unsigned char[LK_PAGE]){0}, kp-k));
    unsigned char *table = malloc(tp);
    LK(table);
    read_at(fd, table, tp, start+kp, "boot");
    LK(!memcmp(table+t, (unsigned char[LK_PAGE]){0}, tp-t));
    LK(!mbedtls_sha1_update(&id, table, t) &&
       !mbedtls_sha1_update(&id, expected+1648, 4) &&
       !mbedtls_sha1_finish(&id, expected+576));
    mbedtls_sha1_free(&id);
    LK(!memcmp(hdr, expected, sizeof(hdr)));
    uint32_t dt[16] = {0xd7b7ab1e, t, 32, 32, 1, 32, LK_PAGE, 0, t-64, 64};
    for (unsigned i = 0; i < 16; i++)
        LK(be32(table+4*i) == dt[i]);
    lk_tree(table+64, t-64, kernel, root, r, d);
    free(table);
}
