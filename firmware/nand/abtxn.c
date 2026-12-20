// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "abtxn.h"
#include <fcntl.h>
#include <limits.h>
#include <mbedtls/sha256.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define HEX "0123456789abcdef"
#define FILE_NAME "transaction.json"
enum { LIMIT = 640 };

static int hexstr(const char *s, size_t n)
{
    return strnlen(s,n+1)==n && strspn(s,HEX)==n;
}

int ab_uuid(const char *s)
{
    if (!s || strnlen(s,37)!=36)
        return 0;
    for (unsigned i=0;i<36;i++) {
        int dash = i==8 || i==13 || i==18 || i==23;
        if (dash ? s[i]!='-' : !strchr(HEX,s[i]))
            return 0;
    }
    return 1;
}

static int valid(const struct ab_txn *t)
{
    const char *p=t->phase,*q=t->purpose;
    return t->serial>=8 && t->serial<=INT_MAX && hexstr(t->batch,32) &&
        ab_uuid(t->boot_id) && hexstr(t->config_sha256,64) &&
        hexstr(t->manifest_sha256,64) && hexstr(t->control,16) &&
        ((t->source=='a' && t->target=='b') || (t->source=='b' && t->target=='a')) &&
        (!strcmp(p,"prepared") || !strcmp(p,"writing") || !strcmp(p,"pending") ||
         !strcmp(p,"confirmed") || !strcmp(p,"await-return") || !strcmp(p,"syncing") ||
         !strcmp(p,"complete") || !strcmp(p,"failed") ||
         (!strcmp(p,"standby") && t->serial>=10 &&
          (!strcmp(q,"mirror") || !strcmp(q,"repair")))) &&
        (!strcmp(q,"upgrade") || !strcmp(q,"mirror") || !strcmp(q,"repair") ||
         (!strcmp(q,AB_RESIDENT_PURPOSE) && t->serial>=AB_RESIDENT_MIN && t->target=='a' &&
          !strcmp(p,"pending") && !strcmp(t->control,AB_RESIDENT_TRIAL) &&
          !strcmp(t->config_sha256,AB_RESET_SHA256)) ||
         (( !strcmp(q,"bootstrap") || !strcmp(q,"rollback-test")) &&
          t->serial==8 && t->target=='a'));
}

static int encode(const struct ab_txn *t, char *s)
{
    if (!valid(t))
        return -1;
    int n=snprintf(s,LIMIT,
        "{\"batch\":\"%s\",\"boot_id\":\"%s\",\"config_sha256\":\"%s\","
        "\"control\":\"%s\",\"manifest_sha256\":\"%s\",\"phase\":\"%s\","
        "\"purpose\":\"%s\",\"serial\":%u,\"source\":\"%c\",\"target\":\"%c\"}\n",
        t->batch,t->boot_id,t->config_sha256,t->control,t->manifest_sha256,
        t->phase,t->purpose,t->serial,t->source,t->target);
    return n>0 && n<LIMIT ? n : -1;
}

static int decode(const char *buf, ssize_t size, struct ab_txn *out)
{
    struct ab_txn t={0};
    char serial[11],canonical[LIMIT];
    if (sscanf(buf,
        "{\"batch\":\"%32[0-9a-f]\",\"boot_id\":\"%36[0-9a-f-]\",\"config_sha256\":\"%64[0-9a-f]\","
        "\"control\":\"%16[0-9a-f]\",\"manifest_sha256\":\"%64[0-9a-f]\",\"phase\":\"%15[a-z-]\","
        "\"purpose\":\"%15[a-z-]\",\"serial\":%10[0-9],\"source\":\"%c\",\"target\":\"%c\"}",
        t.batch,t.boot_id,t.config_sha256,t.control,t.manifest_sha256,
        t.phase,t.purpose,serial,&t.source,&t.target)!=10)
        return -1;
    unsigned long n=strtoul(serial,NULL,10);
    if (n>INT_MAX)
        return -1;
    t.serial=n;
    if (encode(&t,canonical)!=size || memcmp(canonical,buf,size))
        return -1;
    *out=t;
    return 0;
}

static int private_dir(const char *path)
{
    struct stat st;
    int fd=open(path,O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW|O_RDONLY);
    if (fd>=0 && (fstat(fd,&st) || st.st_uid!=geteuid() || st.st_mode!=(S_IFDIR|0700))) {
        close(fd);
        return -1;
    }
    return fd;
}

int ab_txn_read(const char *path, struct ab_txn *out)
{
    int dir=private_dir(path);
    if (dir<0)
        return -1;
    int fd=openat(dir,FILE_NAME,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
    int ok=0;
    if (fd>=0) {
        struct stat st,after;
        char buf[LIMIT+1];
        if (!fstat(fd,&st) && st.st_mode==(S_IFREG|0600) && st.st_uid==geteuid() &&
            st.st_nlink==1 && st.st_size>0 && st.st_size<LIMIT &&
            read(fd,buf,LIMIT)==st.st_size &&
            !fstatat(dir,FILE_NAME,&after,AT_SYMLINK_NOFOLLOW) &&
            st.st_dev==after.st_dev && st.st_ino==after.st_ino &&
            st.st_ctim.tv_sec==after.st_ctim.tv_sec && st.st_ctim.tv_nsec==after.st_ctim.tv_nsec) {
            buf[st.st_size]=0;
            ok=!decode(buf,st.st_size,out);
        }
        if (close(fd))
            ok=0;
    }
    return !close(dir) && ok ? 0 : -1;
}

int ab_txn_write(const char *path, const struct ab_txn *t)
{
    char s[LIMIT],temp[48];
    int n=encode(t,s);
    if (n<0)
        return -1;
    int dir=private_dir(path);
    if (dir<0)
        return -1;
    snprintf(temp,sizeof(temp),".txn-%ld",(long)getpid());
    int fd=openat(dir,temp,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    int ok=0;
    if (fd>=0) {
        ok=write(fd,s,n)==n && !fsync(fd);
        if (close(fd))
            ok=0;
        if (!ok || renameat(dir,temp,dir,FILE_NAME)) {
            unlinkat(dir,temp,0);
            ok=0;
        } else
            ok=!fsync(dir);
    }
    return !close(dir) && ok ? 0 : -1;
}

int ab_txn_matches(const struct ab_txn *t, const struct ab_release *r)
{
    return t->serial==r->serial && !strcmp(t->batch,r->batch) &&
           !strcmp(t->manifest_sha256,r->manifest_sha256);
}

int ab_factory_slots(const char *control,char active)
{
    if ((active!='a' && active!='b') || !hexstr(control,16)) return 0;
    for (int i=0;i<2;i++) {
        const char *s=control+8*i;
        if (s[0]!='0' || s[1]!=(active=='a'+i?'f':'e') ||
            s[2]!='0' || s[3]>'6' || s[4]!='0' || s[5]>'1' ||
            s[6]!='0' || (s[7]!='0' && s[7]!='2')) return 0;
        const char *peer=control+8*(1-i);
        if (s[7]=='2' && (s[5]!='1' || peer[5]!='0' || peer[7]!='0')) return 0;
    }
    return 1;
}

/* A staged standby has not booted. Its control describes the result of
 * the source's copy; LK may later select it after either slot has failed. */
int ab_factory_seed(const struct ab_txn *t)
{
    if (!valid(t) || t->serial<10) return 0;
    const char *src=t->control+8*(t->source=='b');
    const char *dst=t->control+8*(t->target=='b');
    if (!strcmp(t->purpose,"upgrade"))
        return !strcmp(t->phase,"pending") && ab_factory_slots(t->control,t->target) &&
            !memcmp(dst,"0f030000",8) && !memcmp(src+4,"0100",4);
    return !strcmp(t->phase,"standby") && ab_factory_slots(t->control,t->source) &&
        src[3]=='0' && src[5]=='1' && dst[3]=='0';
}

const char *ab_seed_mode(const struct ab_txn *t, const struct ab_release *r, char active,
                         const char *id, const char *control, int rollback)
{
    if (r->version==2) {
        if (!strcmp(t->purpose,AB_RESIDENT_PURPOSE))
            return valid(t) && ab_txn_matches(t,r) && !rollback && active=='a' &&
                ab_uuid(id) && strcmp(t->boot_id,id) &&
                (!strcmp(control,AB_RESIDENT_TRIAL) || !strcmp(control,AB_RESIDENT_LAST))
                ? "reset" : NULL;
        if (rollback || active!=t->target || !ab_txn_matches(t,r) ||
            !ab_factory_seed(t) || !ab_uuid(id) || !strcmp(id,t->boot_id) ||
            !ab_factory_slots(control,active)) return NULL;
        if (!strcmp(t->phase,"pending")) {
            unsigned i=8*(active=='b');
            if (memcmp(control+i+4,"0000",4) || memcmp(control+8-i+4,"0100",4))
                return NULL;
        }
        return "keep";
    }
    const char *a="0f0500000e000100", *b="0e0001000f050000";
    if (!valid(t) || !ab_txn_matches(t,r) || strcmp(t->phase,"pending") ||
        t->target!=active || !ab_uuid(id) || !strcmp(t->boot_id,id) ||
        strcmp(t->control,active=='a'?a:b) ||
        (strcmp(control,t->control) &&
         strcmp(control,active=='a'?"0f0600000e000100":"0e0001000f060000")) ||
        rollback!=(!strcmp(t->purpose,"rollback-test")))
        return NULL;
    unsigned char hash[32];
    if (mbedtls_sha256((const unsigned char *)"reset\n",6,hash,0))
        return NULL;
    char reset[65];
    for (int i=0;i<32;i++)
        snprintf(reset+2*i,3,"%02x",hash[i]);
    int initial=rollback || !strcmp(t->purpose,"bootstrap");
    if (initial != !strcmp(reset,t->config_sha256))
        return NULL;
    return initial ? "reset" : "keep";
}
