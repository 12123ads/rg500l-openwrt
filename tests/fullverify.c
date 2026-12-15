/* Host harness for firmware/full/verify.c.
 *
 * The production source is compiled verbatim against the generated
 * single-slot header.  rg_hash is a local SHA-256 so the metadata emitted by
 * the real host packer can be compared.  The program opens the package the
 * way the caller must: read-only, O_NOFOLLOW and initially CLOEXEC.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include "rgfull.h"

#define HEX "0123456789abcdef"

struct sha256 {
    uint32_t state[8];
    uint64_t bytes;
    unsigned char block[64];
    size_t used;
};

static const uint32_t sha_k[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5,
    0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
    0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
    0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5,
    0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

static uint32_t rotate(uint32_t value, unsigned bits)
{
    return (value >> bits) | (value << (32 - bits));
}

static void sha_transform(struct sha256 *sha, const unsigned char *block)
{
    uint32_t words[64], work[8];
    uint32_t t1, t2;

    for (unsigned i = 0; i < 16; i++)
        words[i] = ((uint32_t)block[4 * i] << 24) |
                   ((uint32_t)block[4 * i + 1] << 16) |
                   ((uint32_t)block[4 * i + 2] << 8) | block[4 * i + 3];
    for (unsigned i = 16; i < 64; i++) {
        uint32_t s0 = rotate(words[i - 15], 7) ^ rotate(words[i - 15], 18) ^
                      (words[i - 15] >> 3);
        uint32_t s1 = rotate(words[i - 2], 17) ^ rotate(words[i - 2], 19) ^
                      (words[i - 2] >> 10);

        words[i] = words[i - 16] + s0 + words[i - 7] + s1;
    }
    memcpy(work, sha->state, sizeof(work));
    for (unsigned i = 0; i < 64; i++) {
        uint32_t s1 = rotate(work[4], 6) ^ rotate(work[4], 11) ^
                      rotate(work[4], 25);
        uint32_t choose = (work[4] & work[5]) ^ (~work[4] & work[6]);
        uint32_t s0 = rotate(work[0], 2) ^ rotate(work[0], 13) ^
                      rotate(work[0], 22);
        uint32_t majority = (work[0] & work[1]) ^ (work[0] & work[2]) ^
                            (work[1] & work[2]);

        t1 = work[7] + s1 + choose + sha_k[i] + words[i];
        t2 = s0 + majority;
        work[7] = work[6];
        work[6] = work[5];
        work[5] = work[4];
        work[4] = work[3] + t1;
        work[3] = work[2];
        work[2] = work[1];
        work[1] = work[0];
        work[0] = t1 + t2;
    }
    for (unsigned i = 0; i < 8; i++)
        sha->state[i] += work[i];
}

static void sha_init(struct sha256 *sha)
{
    static const uint32_t initial[8] = {
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    };

    memcpy(sha->state, initial, sizeof(initial));
    sha->bytes = 0;
    sha->used = 0;
}

static void sha_update(struct sha256 *sha, const unsigned char *data,
                       size_t length)
{
    sha->bytes += length;
    while (length) {
        size_t part = sizeof(sha->block) - sha->used;

        if (part > length)
            part = length;
        memcpy(sha->block + sha->used, data, part);
        sha->used += part;
        data += part;
        length -= part;
        if (sha->used == sizeof(sha->block)) {
            sha_transform(sha, sha->block);
            sha->used = 0;
        }
    }
}

static void sha_final(struct sha256 *sha, unsigned char out[32])
{
    unsigned char pad[72];
    uint64_t bits = sha->bytes * 8;
    size_t used = 0;

    pad[used++] = 0x80;
    while ((sha->used + used) % 64 != 56)
        pad[used++] = 0;
    for (int i = 7; i >= 0; i--)
        pad[used++] = (unsigned char)(bits >> (8 * i));
    sha_update(sha, pad, used);
    for (unsigned i = 0; i < 8; i++) {
        out[4 * i] = (unsigned char)(sha->state[i] >> 24);
        out[4 * i + 1] = (unsigned char)(sha->state[i] >> 16);
        out[4 * i + 2] = (unsigned char)(sha->state[i] >> 8);
        out[4 * i + 3] = (unsigned char)sha->state[i];
    }
}

void rg_hash(int fd, off_t offset, size_t length, size_t ff_padding,
             char digest[65])
{
    unsigned char out[32], chunk[65536];
    struct sha256 sha;

    sha_init(&sha);
    while (length) {
        size_t part = length > sizeof(chunk) ? sizeof(chunk) : length;

        if (pread(fd, chunk, part, offset) != (ssize_t)part)
            rg_fail("hash");
        sha_update(&sha, chunk, part);
        offset += (off_t)part;
        length -= part;
    }
    while (ff_padding) {
        size_t part = ff_padding > sizeof(chunk) ? sizeof(chunk) : ff_padding;

        memset(chunk, 0xff, part);
        sha_update(&sha, chunk, part);
        ff_padding -= part;
    }
    sha_final(&sha, out);
    for (unsigned i = 0; i < 32; i++) {
        digest[2 * i] = HEX[out[i] >> 4];
        digest[2 * i + 1] = HEX[out[i] & 15];
    }
    digest[64] = 0;
}

_Noreturn void rg_fail(const char *phase)
{
    fprintf(stderr, "RG-FULL STOP %s\n", phase);
    exit(1);
}

int main(int argc, char **argv)
{
    struct rg_image image = {0};
    struct stat status;
    struct dirent *entry;
    int fd, flags, extra = 0;
    DIR *folder;

    if (argc < 3 || argc > 4)
        return 2;
    umask(077);
    fd = open(argv[1], O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return 3;
    if (argc == 4 && !strcmp(argv[3], "plain")) {
        flags = fcntl(fd, F_GETFD);
        if (flags < 0 || fcntl(fd, F_SETFD, flags & ~FD_CLOEXEC))
            return 3;
    }
    if (fstat(fd, &status) || status.st_size <= 0)
        return 3;
    if (argc == 4 && !strcmp(argv[3], "short"))
        rg_verify(fd, (size_t)status.st_size - 1, argv[2], &image);
    else
        rg_verify(fd, (size_t)status.st_size, argv[2], &image);

    flags = fcntl(fd, F_GETFD);
    folder = opendir("/tmp");
    if (folder) {
        while ((entry = readdir(folder)))
            if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, ".."))
                extra++;
        closedir(folder);
    }
    printf("PASS %lld %zu %lld %zu %lld %zu %d %d %d %d\n",
           (long long)image.boot_off, image.boot_len,
           (long long)image.root_off, image.root_len,
           (long long)image.sig_off, image.sig_len,
           image.root_lebs, image.data_lebs,
           flags >= 0 && (flags & FD_CLOEXEC) ? 1 : 0, !extra);
    return 0;
}
