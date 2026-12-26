// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "abprofile.h"
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <zlib.h>

typedef unsigned char byte;

/* Read one gzip member. The enclosing kernel may contain more bytes. */
static byte *member(const byte *src, unsigned avail, unsigned limit, unsigned *length,
                    unsigned *consumed)
{
    z_stream z = {.next_in = (byte *)src, .avail_in = avail};
    if (inflateInit2(&z, 31) != Z_OK)
        return NULL;
    byte *data = NULL;
    unsigned capacity = 0;
    int rc = Z_OK;
    while (rc == Z_OK && capacity < limit) {
        capacity = !capacity ? 65536 : capacity * 2;
        if (capacity > limit) capacity = limit;
        byte *next = realloc(data, capacity);
        if (!next) break;
        data = next;
        z.next_out = data + z.total_out;
        z.avail_out = capacity - z.total_out;
        rc = inflate(&z, Z_NO_FLUSH);
    }
    *length = z.total_out;
    *consumed = z.total_in;
    if (inflateEnd(&z) == Z_OK && rc == Z_STREAM_END)
        return data;
    free(data);
    return NULL;
}

static int has_line(const byte *cfg, unsigned n, const char *line)
{
    size_t len = strlen(line);
    const byte *p = memmem(cfg, n, line, len);
    return p && (p == cfg || p[-1] == '\n') &&
        (p + len == cfg + n || p[len] == '\n');
}

static int config_ok(const byte *image, unsigned n, int med)
{
    const byte *cfg = memmem(image, n, "IKCFG_ST", 8);
    if (!cfg) return 0;
    cfg += 8;
    unsigned avail = (unsigned)(image + n - cfg), size, used;
    byte *raw = member(cfg, avail, 1u<<20, &size, &used);
    if (!raw) return 0;
    int ok = avail - used >= 8 && !memcmp(cfg + used, "IKCFG_ED", 8) &&
        has_line(raw, size, "CONFIG_ARM64=y");
    static const char *const modes[] = {"CONFIG_RG500L_MED", "CONFIG_RG500L_MED_RESIDENT",
        "CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT", "CONFIG_RG500L_MED_TRIAL", "CONFIG_RG500L_MED_PEER"};
    for (unsigned i = 0; ok && i < sizeof(modes)/sizeof(*modes); i++) {
        char option[64];
        size_t len = strlen(modes[i]);
        memcpy(option, modes[i], len);
        memcpy(option + len, "=y", 3);
        ok = has_line(raw, size, option) == (i < 3 && med);
        option[len+1] = 'm';
        ok = ok && !has_line(raw, size, option);
    }
    free(raw);
    return ok;
}

static int hex8(const byte *p, unsigned *out)
{
    unsigned value = 0;
    for (unsigned i = 0; i < 8; i++) {
        unsigned c = p[i];
        if (c >= '0' && c <= '9') c -= '0';
        else if ((c | 32) >= 'a' && (c | 32) <= 'f') c = (c | 32) - 'a' + 10;
        else return 0;
        value = value * 16 + c;
    }
    *out = value;
    return 1;
}

static int pid1_ok(const byte *raw, unsigned size, int med)
{
    size_t pos = 0;
    int found = 0;
    while (size - pos >= 110) {
        const byte *h = raw + pos;
        unsigned pathlen, length, mode, uid, gid, links;
        if (memcmp(h, "070701", 6) || !hex8(h+94, &pathlen) || !pathlen ||
            !hex8(h+54, &length) || !hex8(h+14, &mode) || !hex8(h+22, &uid) ||
            !hex8(h+30, &gid) || !hex8(h+38, &links)) return 0;
        pos += 110;
        const char *path = (const char *)raw + pos;
        if (pathlen > size - pos || strnlen(path, pathlen) != pathlen - 1) return 0;
        pos = (pos + pathlen + 3) & ~(size_t)3;
        if (pos > size || length > size - pos) return 0;
        const byte *data = raw + pos;
        pos = (pos + length + 3) & ~(size_t)3;
        if (pos > size) return 0;
        if (!strcmp(path, "TRAILER!!!")) {
            if (length || !found) return 0;
            while (pos < size) if (raw[pos++]) return 0;
            return 1;
        }
        if (!strncmp(path, "./", 2)) path += 2;
        if (*path == '/') path++;
        if (strcmp(path, "init")) continue;
        if (found++ || !S_ISREG(mode) || !(mode & 0100) || (mode & 022) ||
            uid || gid || links != 1 || length < 20 || memcmp(data, "\177ELF\2\1\1", 7) ||
            data[18] != 0xb7 || data[19]) return 0;
        static const char endpoint[] = "/sys/kernel/rg500l_med_start";
        static const char marker[] = "/proc/device-tree/chosen/rg500l,med-resident";
        static const char handoff[] = "RG-OVERLAY verified resident\n";
        if (!memmem(data, length, handoff, sizeof(handoff)-1) ||
            !!memmem(data, length, endpoint, sizeof(endpoint)) != med ||
            !!memmem(data, length, marker, sizeof(marker)) != med) return 0;
    }
    return 0;
}

static int cpio_prefix(const byte *src, unsigned size)
{
    byte prefix[6];
    z_stream z = {.next_in = (byte *)src, .avail_in = size,
                  .next_out = prefix, .avail_out = sizeof(prefix)};
    if (inflateInit2(&z, 31) != Z_OK) return 0;
    int rc = inflate(&z, Z_NO_FLUSH);
    int ok = (rc == Z_OK || rc == Z_STREAM_END) && !z.avail_out && !memcmp(prefix, "070701", 6);
    return inflateEnd(&z) == Z_OK && ok;
}

int ab_boot_profile(const byte *image, unsigned size, int med)
{
    static const char transport[] = "RG-MED resident transport";
    static const char endpoint[] = "rg500l_med_start";
    const byte *end = image + size, *start = image;
    if (size < 64 || memcmp(image+56, "ARM\x64", 4) || !config_ok(image, size, med) ||
        !!memmem(image, size, transport, sizeof(transport)-1) != med ||
        !!memmem(image, size, endpoint, sizeof(endpoint)) != med) return 0;
    int found = 0;
    while ((start = memmem(start, end-start, "\x1f\x8b\x08", 3))) {
        unsigned avail = end - start;
        if (cpio_prefix(start, avail)) {
            unsigned length, used;
            byte *raw = member(start, avail, 32u<<20, &length, &used);
            int ok = raw && !found && pid1_ok(raw, length, med);
            free(raw);
            if (!ok) return 0;
            found = 1;
        }
        start++;
    }
    return found;
}
