// SPDX-License-Identifier: GPL-2.0-only
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "abmedia.h"
#include <dirent.h>
#include <fcntl.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <unistd.h>

enum { PAGE = 4096, PEB = 262144, LEB = PEB - 2*PAGE, LAYOUT = 0x7fffefff,
       RECORD = 172, USED = 128*RECORD, IO = 6*PAGE, ROOT = 14 };
typedef unsigned char byte;

static unsigned word(const byte *p)
{
    return (unsigned)p[0]<<24 | p[1]<<16 | p[2]<<8 | p[3];
}

static uint64_t wide(const byte *p)
{
    return (uint64_t)word(p)<<32 | word(p+4);
}

static unsigned crc(const byte *p, size_t n)
{
    unsigned v = ~0u;
    while (n--) {
        v ^= *p++;
        for (int i = 0; i < 8; i++)
            v = (v>>1) ^ (0xedb88320u & -(v&1));
    }
    return v;
}

static int filled(const byte *p, size_t n, byte value)
{
    return !n || (*p == value && !memcmp(p, p+1, n-1));
}

static int geometry(const struct ab_slot *s)
{
    return s->root_lebs >= 24 && s->root_lebs <= 32 &&
           s->data_lebs == 940-s->root_lebs;
}

static int bound(int fd, const struct ab_region *r)
{
    struct stat st;
    char hash[65];
    return !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size == r->length &&
           !ab_sha256_fd(fd, r->length, hash) && !strcmp(hash, r->sha256);
}

static int table(const struct ab_slot *s, const byte *body)
{
    for (unsigned i = 0; i < 128; i++) {
        const byte *p = body + i*RECORD;
        if (word(p+168) != crc(p, 168))
            return 0;
        if (i >= 2) {
            if (!filled(p, 168, 0))
                return 0;
            continue;
        }
        const char *name = i ? "rootfs_data" : "rootfs";
        size_t len = strlen(name);
        if (word(p) != (i ? s->data_lebs : s->root_lebs) ||
            word(p+4) != 1 || word(p+8) || word(p+12) != 0x01000000u + len ||
            memcmp(p+16, name, len) || !filled(p+16+len, 152-len, 0))
            return 0;
    }
    return (filled(body+USED, IO-USED, 0) || filled(body+USED, IO-USED, 255)) &&
           filled(body+IO, LEB-IO, 255);
}

enum mode { COMPACT, GENERATED, INSTALLED, ACTIVE_ROOT };
struct mapping {
    uint64_t seq;
    off_t pos;
};

static int scan(const struct ab_slot *s, int fd, enum mode mode, unsigned *image,
                int root, int data)
{
    struct stat st;
    struct mapping roots[32] = {{0}};
    byte initial[32] = {0};
    uint64_t layouts[2] = {0}, versions[1024], config[916] = {0};
    unsigned count = 0, mapped = 0, blocks = 1024, good = 0;
    int active = mode == ACTIVE_ROOT;
    int installed = mode == INSTALLED || active;
    ssize_t span = active ? 2*PAGE : PEB;
    if (!geometry(s) || fstat(fd, &st))
        return -1;
    int device = installed && S_ISCHR(st.st_mode);
    if (device) {
        struct mtd_info_user info;
        if (ioctl(fd, MEMGETINFO, &info) || info.size != blocks*PEB ||
            info.erasesize != PEB || info.writesize != PAGE)
            return -1;
    } else {
        if (!S_ISREG(st.st_mode) || st.st_size % PEB || st.st_size > 1024*PEB)
            return -1;
        blocks = st.st_size / PEB;
        if (installed ? blocks != 1024 : blocks <= 2+s->root_lebs || blocks > 942)
            return -1;
    }
    if (data >= 0 && (fstat(data, &st) || st.st_size != (blocks-2-s->root_lebs)*LEB))
        return -1;
    byte *buf = malloc(PEB + IO + (data >= 0 ? LEB : 0));
    if (!buf)
        return -1;
    byte *v = buf+PAGE, *body = v+PAGE, *first = buf+PEB;
    int rc = -1;
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    for (unsigned i = 0; i < blocks; i++) {
        off_t pos = (off_t)i*PEB;
        if (device) {
            int bad = ioctl(fd, MEMGETBADBLOCK, &pos);
            if (bad < 0)
                goto done;
            if (bad)
                continue;
        }
        good++;
        if (pread(fd, buf, span, pos) != span)
            goto done;
        if (installed && filled(buf, span, 255))
            continue;
        unsigned seq = word(buf+24);
        if (!seq || (*image && *image != seq) || memcmp(buf, "UBI#\1", 5) ||
            wide(buf+8) > 0x7fffffff || word(buf+16) != PAGE ||
            word(buf+20) != 2*PAGE || word(buf+60) != crc(buf, 60))
            goto done;
        *image = seq;
        if (installed && filled(v, 64, 255) && (active || filled(body, LEB, 255)))
            continue;
        unsigned id = word(v+8), n = word(v+12), len = word(v+20);
        uint64_t sq = wide(v+40);
        if (memcmp(v, "UBI!\1\1", 6) || word(v+60) != crc(v, 60) ||
            v[7] != (id == LAYOUT ? 5 : 0) || word(v+24) || word(v+28) ||
            v[6] > 1 || (v[6] ? !sq || !len || len > LEB : len || word(v+32)))
            goto done;
        /* Ordinary roots are read in logical order after generation selection.
         * Tables and copied roots also need their erased tails checked. */
        if (active && (id == LAYOUT || v[6])) {
            ssize_t need = id == 1 ? len : LEB;
            if (pread(fd, body, need, pos+2*PAGE) != need)
                goto done;
        }
        if (v[6] && crc(body,len) != word(v+32))
            goto done;
        if (sq) {
            for (unsigned j = 0; j < count; j++)
                if (versions[j] == sq)
                    goto done;
            versions[count++] = sq;
        }
        if (!installed) {
            unsigned start = 2+s->root_lebs;
            if (i < 2 ? id != LAYOUT || n != i :
                (sq || v[6] || (i < start ? id || n != i-2 : id != 1 || n != i-start)))
                goto done;
        }
        if (id == LAYOUT) {
            if (n > 1 || layouts[n] || !table(s, body) ||
                (mode == GENERATED ? v[6] || sq : !v[6] || len != IO))
                goto done;
            if (!layouts[0] && !layouts[1])
                memcpy(first, body, IO);
            else if (memcmp(first, body, IO))
                goto done;
            layouts[n] = sq ? sq : 1;
        } else if (!id) {
            if (n >= s->root_lebs || (v[6] && (len % PAGE || !filled(body+len, LEB-len, 255))) ||
                (!sq && initial[n]))
                goto done;
            if (!sq)
                initial[n] = 1;
            if (!roots[n].pos || sq > roots[n].seq)
                roots[n] = (struct mapping){sq, pos+2*PAGE};
        } else if (id == 1) {
            if (n >= s->data_lebs || (config[n] && (!sq || config[n] == UINT64_MAX)))
                goto done;
            config[n] = sq ? sq : UINT64_MAX;
            mapped++;
            if (data >= 0 && (pread(data, first+IO, LEB, (off_t)n*LEB) != LEB ||
                              memcmp(body, first+IO, LEB)))
                goto done;
        } else
            goto done;
    }
    if (!mapped || !layouts[0] || !layouts[1] || (installed && good < 944) ||
        (mode == COMPACT && layouts[1] <= layouts[0]) || mbedtls_sha256_starts(&ctx, 0))
        goto done;
    for (unsigned i = 0; i < s->root_lebs; i++)
        if (!roots[i].pos || pread(fd, buf, LEB, roots[i].pos) != LEB ||
            mbedtls_sha256_update(&ctx, buf, LEB) ||
            (root >= 0 && write(root, buf, LEB) != LEB))
            goto done;
    byte hash[32];
    char hex[65];
    if (mbedtls_sha256_finish(&ctx, hash))
        goto done;
    for (unsigned i = 0; i < 32; i++)
        snprintf(hex+2*i, 3, "%02x", hash[i]);
    rc = strcmp(hex, s->root_sha256) ? -1 : 0;
done:
    mbedtls_sha256_free(&ctx);
    free(buf);
    return rc;
}

int ab_check_template(const struct ab_slot *s, int fd)
{
    unsigned seq = 0;
    return geometry(s) && bound(fd, &s->regions[ROOT]) ?
        scan(s, fd, COMPACT, &seq, -1, -1) : -1;
}

int ab_check_payloads(const struct ab_slot *s, const struct ab_payloads *files, unsigned index)
{
    if (index > 1)
        return -1;
    const int *fd = files->fd[index];
    for (unsigned i = 12; i <= ROOT; i++)
        if (s->regions[i].mtd != 27 + index*13 + i-12 ||
            (i != ROOT && !bound(fd[i], &s->regions[i])))
            return -1;
    return ab_check_template(s, fd[ROOT]);
}

int ab_check_installed(const struct ab_slot *s, int fd)
{
    unsigned seq = 0;
    return scan(s, fd, INSTALLED, &seq, -1, -1);
}

int ab_check_active_root(const struct ab_slot *s, int fd)
{
    unsigned seq = 0;
    return scan(s, fd, ACTIVE_ROOT, &seq, -1, -1);
}

#ifndef AB_MEDIA_TEST_BIN
#define TOOL(name) "/rom/lib/ld-musl-aarch64.so.1", "--library-path", \
    "/rom/usr/lib/rg-ab/lib:/rom/lib:/rom/usr/lib", "/rom/usr/lib/rg-ab/bin/" name
#else
#define TOOL(name) AB_MEDIA_TEST_BIN "/" name
#endif

static int run(int dir, char *const argv[])
{
    pid_t pid = fork();
    if (!pid) {
        umask(077);
        if (!fchdir(dir))
            execve(argv[0], argv, (char *const[]){"LC_ALL=C", NULL});
        _exit(127);
    }
    int status;
    return pid > 0 && waitpid(pid, &status, 0) == pid && WIFEXITED(status) &&
           !WEXITSTATUS(status) ? 0 : -1;
}

static int space(int fd, uint64_t need)
{
    struct statvfs fs;
    return !fstatvfs(fd, &fs) && fs.f_frsize && fs.f_bavail >=
           (need + fs.f_frsize-1) / fs.f_frsize;
}

static int copy_range(int out, int in, off_t start, off_t end)
{
    byte buf[16384];
    for (; start < end; start += sizeof buf)
        if (pread(in, buf, sizeof buf, start) != sizeof buf ||
            write(out, buf, sizeof buf) != sizeof buf)
            return -1;
    return 0;
}

int ab_materialize(const struct ab_slot *s, int fd, const char *seed,
                   const char *output, char digest[65])
{
    struct stat st;
    if (!geometry(s) || seed[0] != '/' || lstat(seed, &st) || !S_ISDIR(st.st_mode) ||
        (st.st_mode & 077) || !bound(fd, &s->regions[ROOT]))
        return -1;
#ifdef AB_MEDIA_TEST_BIN
    char tmp[] = AB_MEDIA_TEST_BIN "/rg-ab-media.XXXXXX";
#else
    char tmp[] = "/tmp/rg-ab-media.XXXXXX";
#endif
    if (!mkdtemp(tmp))
        return -1;
    int dir = open(tmp, O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    int root = -1, ini = -1, data = -1, media = -1, out = -1, rc = -1;
    unsigned seq = 0, prefix = (2+s->root_lebs)*PEB;
    char count[16], number[16];
    snprintf(count, sizeof count, "%u", s->data_lebs);
    char *mkfs[] = {TOOL("mkfs.ubifs"), "-m","4096","-e","253952","-c",count,
                    "-r",(char *)seed,"-o","data",NULL};
    char *ubinize[] = {TOOL("ubinize"), "-p","262144","-m","4096","-O","4096",
                       "-Q",number,"-o","media","ini",NULL};
    int create = O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC|O_NOFOLLOW;
    if (dir < 0 || !space(dir, 2*prefix) ||
        (root = openat(dir,"root",create,0600)) < 0 ||
        scan(s, fd, COMPACT, &seq, root, -1) || fsync(root) ||
        (ini = openat(dir,"ini",create,0600)) < 0 ||
        dprintf(ini, "[root]\nmode=ubi\nvol_id=0\nvol_type=dynamic\nvol_name=rootfs\n"
                "image=root\nvol_size=%u\n[data]\nmode=ubi\nvol_id=1\nvol_type=dynamic\n"
                "vol_name=rootfs_data\nimage=data\nvol_size=%u\n",
                s->root_lebs*LEB, s->data_lebs*LEB) < 0 || fsync(ini) || run(dir,mkfs))
        goto done;
    snprintf(number, sizeof number, "%u", seq);
    int read_flags = O_RDONLY|O_CLOEXEC|O_NOFOLLOW;
    if ((data = openat(dir,"data",read_flags)) < 0 || fstat(data,&st) ||
        st.st_size <= 0 || st.st_size % LEB || st.st_size/LEB > s->data_lebs)
        goto done;
    off_t size = prefix + st.st_size/LEB*PEB;
    if (!space(dir,size) || run(dir,ubinize) ||
        (media = openat(dir,"media",read_flags)) < 0 ||
        scan(s,media,GENERATED,&seq,-1,data) ||
        (out = open(output,create,0600)) < 0 || !space(out,size) ||
        copy_range(out,fd,0,prefix) || copy_range(out,media,prefix,size) ||
        fsync(out) || !bound(fd,&s->regions[ROOT]) ||
        scan(s,out,COMPACT,&seq,-1,data) || ab_sha256_fd(out,size,digest))
        goto done;
    rc = 0;
done:
    if (out >= 0) {
        if (close(out))
            rc = -1;
        if (rc)
            unlink(output);
    }
    if (media >= 0) close(media);
    if (data >= 0) close(data);
    if (ini >= 0) close(ini);
    if (root >= 0) close(root);
    if (dir >= 0) {
        unlinkat(dir,"media",0);
        unlinkat(dir,"data",0);
        unlinkat(dir,"ini",0);
        unlinkat(dir,"root",0);
        close(dir);
    }
    rmdir(tmp);
    return rc;
}
