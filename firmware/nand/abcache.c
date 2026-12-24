// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "abruntime.h"
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define TMP "/tmp/rg-ab-cache.XXXXXX"
#define HEX "0123456789abcdef"

static int private_dir(const char *path)
{
    struct stat st;
    return !lstat(path,&st) && st.st_uid==geteuid() && st.st_mode==(S_IFDIR|0700);
}

static int regular(const char *path)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    struct stat st;
    if (fd<0) return -1;
    if (!fstat(fd,&st) && st.st_uid==geteuid() && st.st_nlink==1 &&
        st.st_mode==(S_IFREG|0600)) return fd;
    close(fd);
    return -1;
}

static int sync_dir(const char *path)
{
    int fd=open(path,O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
    if (fd<0) return -1;
    int rc=fsync(fd);
    return close(fd) || rc ? -1 : 0;
}

static int discard(const char *path,const struct stat *st,int type,struct FTW *info)
{
    (void)st;
    (void)info;
    return type==FTW_DP ? rmdir(path) : unlink(path);
}

static int cleanup(const char *path)
{
    return nftw(path,discard,16,FTW_DEPTH|FTW_PHYS|FTW_MOUNT);
}

static int verified(const char *path,struct ab_package *p)
{
    if (ab_verify_open(path,AB_KEY,&p->r,&p->f)) return -1;
    for (unsigned i=0;i<2;i++)
        if (ab_check_payloads(&p->r.slots[i],&p->f,i) || ab_inner(&p->r,&p->f,i)) {
            ab_close_payloads(&p->f);
            return -1;
        }
    p->source=path;
    return 0;
}

int ab_load_archive(const char *archive,char dir[AB_STAGE_PATH],struct ab_package *p)
{
    int root=ab_unpack_archive(archive,dir);
    if (root>=0 && verified(dir,p)) {
        close(root);
        return -1;
    }
    return root;
}

int ab_load(const char *path,struct ab_package *p)
{
    if (!path || !p) return -1;
    if (strcmp(path,AB_CURRENT) || !private_dir(AB_STATE)) return -1;
    return verified(path,p);
}

static int copy_file(int in,const char *path,size_t limit)
{
    struct stat st;
    if (fstat(in,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 ||
        (size_t)st.st_size>limit) return -1;
    int out=open(path,O_CREAT|O_EXCL|O_CLOEXEC|O_WRONLY,0600);
    if (out<0) return -1;
    char buf[32768];
    off_t pos=0;
    while (pos<st.st_size) {
        size_t n=st.st_size-pos;
        if (n>sizeof(buf)) n=sizeof(buf);
        if (pread(in,buf,n,pos)!=(ssize_t)n || write(out,buf,n)!=(ssize_t)n) break;
        pos+=n;
    }
    int ok=pos==st.st_size && !fsync(out);
    return !close(out) && ok ? 0 : -1;
}

static int same(const struct ab_release *a,const struct ab_release *b)
{
    return a->serial==b->serial && !strcmp(a->batch,b->batch) &&
           !strcmp(a->manifest_sha256,b->manifest_sha256);
}

static int freeze(const char *src,const char *dest,const struct ab_release *r,
                  const struct ab_payloads *files)
{
    char name[512],from[512];
    if (!private_dir(src) || mkdir(dest,0700)) return -1;
    static const char *const metadata[]={"manifest.json","manifest.sig","vendor_info"};
    unsigned count=files ? 3 : 2;
    for (unsigned i=0;i<count;i++) {
        const char *leaf=metadata[i];
        snprintf(from,sizeof(from),"%s/%s",src,leaf);
        snprintf(name,sizeof(name),"%s/%s",dest,leaf);
        int fd=regular(from);
        if (fd<0) return -1;
        int rc=copy_file(fd,name,i==2 ? r->vendor_length : 65536);
        if (close(fd) || rc) return -1;
    }
    struct ab_release check;
    if (!files)
        return sync_dir(dest) || ab_verify_manifest(dest,AB_KEY,&check) ||
               !same(&check,r) ? -1 : 0;
    static const char *const dirs[]={"a","b","payload"};
    for (unsigned i=0;i<3;i++) {
        unsigned slot=i==1;
        enum ab_kind kind=i==2?AB_PAYLOAD:AB_SYSTEM;
        char dir[320];
        int created=0;
        snprintf(dir,sizeof(dir),"%s/%s",dest,dirs[i]);
        for (unsigned j=0;j<16;j++) {
            const struct ab_region *reg=&r->slots[slot].regions[j];
            if (reg->kind!=kind) continue;
            if (!created && mkdir(dir,0700)) return -1;
            created=1;
            snprintf(name,sizeof(name),"%s/%s",dir,reg->name);
            if (copy_file(files->fd[slot][j],name,reg->length)) return -1;
        }
        if (created && sync_dir(dir)) return -1;
    }
    return sync_dir(dest) || ab_verify(dest,AB_KEY,&check) || !same(&check,r) ? -1 : 0;
}

#ifndef AB_SYSUPGRADE
#define AB_SYSUPGRADE "/rom/sbin/sysupgrade"
#endif
#ifndef AB_TAR
#define AB_TAR "/rom/bin/tar"
#endif
static const char *configuration;

int ab_config_source(const char *path)
{
    if (!path || (strcmp(path,"reset") && path[0]!='/')) return -1;
    configuration=path;
    return 0;
}

static int config_hash(const char *path,char digest[65])
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return -1;
    struct stat st;
    int rc=fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=geteuid() ||
           st.st_nlink!=1 || (st.st_mode&0022) || st.st_size<=0 ||
           ab_sha256_fd(fd,st.st_size,digest);
    return close(fd) || rc ? -1 : 0;
}

static int config_command(char *const args[],mode_t mask)
{
    pid_t pid=fork();
    if (!pid) {
        char *env[]={"PATH=/rom/bin:/rom/sbin:/rom/usr/bin:/rom/usr/sbin",NULL};
        umask(mask);
        execve(args[0],args,env);
        _exit(127);
    }
    if (pid<0) return -1;
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return -1;
    return WIFEXITED(status) && !WEXITSTATUS(status) ? 0 : -1;
}

/* Read archive members through tar's stdout only. Require the stopped
 * accounting writer's final sample as well as the active network, management
 * and prefix state. The operator holds a second copy with the supplied hash. */
int ab_visit_backup(const char *expected)
{
    static const char path[]="/tmp/rg-ab-slot.tgz";
    static const char script[]=
        "set -eu -o pipefail\n"
        "changes=$(uci changes); test -z \"$changes\"\n"
        "service=$(ubus -t 3 call service list '{\"name\":\"rg-history\"}'); "
        "case \"$service\" in *'\"running\"'*) exit 1;; esac\n"
        "test -s /etc/rgstats && test -s /tmp/rg-history/state\n"
        "awk -v action=persist -f /rom/usr/libexec/rg500l/history.awk /tmp/rg-history/state | cmp - /etc/rgstats\n"
        "tar -tzf \"$1\" >/dev/null\n"
        "files=$(sysupgrade -l); test -n \"$files\"\n"
        "printf '%s\\n' \"$files\" | while IFS= read -r p; do\n"
        " case \"$p\" in /*) ;; *) exit 1;; esac\n"
        " if test -L \"$p\"; then link=$(readlink \"$p\"); row=$(tar -tvzf \"$1\" \"${p#/}\"); "
        "case \"$row\" in l*\" ${p#/} -> $link\") ;; *) exit 1;; esac; "
        "else test -f \"$p\" && tar -xzOf \"$1\" \"${p#/}\" | cmp - \"$p\" || exit 1; fi\n"
        "done\n";
    char hash[65];
    if (ab_config_source(path) || ab_capture(hash) || strcmp(expected,hash)) return -1;
    char *args[]={"/rom/bin/sh","-c",(char *)script,"sh",(char *)path,NULL};
    return config_command(args,077) || ab_capture(hash) || strcmp(expected,hash) ? -1 : 0;
}

static int config_snapshot(const char *path)
{
    char *args[]={AB_SYSUPGRADE,"-q","-b",(char *)path,NULL};
    return config_command(args,077);
}

static char owned_dir[256];
static char owned_archive[320];
static int config_owned;

/* Remove only this operation's private directory; other paths are untouched. */
void ab_config_end(void)
{
    if (config_owned) cleanup(owned_dir);
    config_owned=0;
    owned_dir[0]=0;
    owned_archive[0]=0;
}

/* The first default-mode call creates one unique 0700 directory and snapshots
 * once; every later call in the same operation hashes that same file.
 * Supplied archives and reset keep their exact behavior and own nothing. */
int ab_capture(char out[65])
{
    if (configuration) {
        if (!strcmp(configuration,"reset")) {
            strcpy(out,AB_RESET_SHA256);
            return 0;
        }
        return config_hash(configuration,out);
    }
    if (config_owned) return config_hash(owned_archive,out);
    char tmp[]=TMP;
    if (!mkdtemp(tmp)) return -1;
    snprintf(owned_dir,sizeof(owned_dir),"%s",tmp);
    snprintf(owned_archive,sizeof(owned_archive),"%s/config.tgz",owned_dir);
    if (config_snapshot(owned_archive) || config_hash(owned_archive,out)) {
        cleanup(owned_dir);
        owned_dir[0]=0;
        owned_archive[0]=0;
        return -1;
    }
    config_owned=1;
    return 0;
}

/* Restore only from the archive already captured for this operation. */
static int config_restore(const char *upper,const char *expected)
{
    if (configuration && !strcmp(configuration,"reset"))
        return strcmp(expected,AB_RESET_SHA256) ? -1 : 0;
    const char *path=configuration ? configuration : owned_archive;
    char digest[65];
    if ((!configuration && !config_owned) || config_hash(path,digest) ||
        strcmp(digest,expected)) return -1;
    char *args[]={AB_TAR,"-xzf",(char *)path,"-C",(char *)upper,NULL};
    /* sysupgrade archives files without parent directory entries. Only tar
     * needs the normal creation mask, otherwise its implicit upper/etc is
     * 0700 and prevents non-root daemons from accessing the merged /etc. */
    return config_command(args,022) || config_hash(path,digest) || strcmp(digest,expected) ? -1 : 0;
}

static int read_record(const char *name,char *buf,size_t size)
{
    if (!private_dir(AB_STATE)) return -1;
    int fd=regular(name);
    if (fd<0) return -1;
    ssize_t n=read(fd,buf,size+1);
    if (close(fd) || n!=(ssize_t)size) return -1;
    buf[size]=0;
    return 0;
}

int ab_applied(char batch[33],char digest[65])
{
    char buf[99];
    if (read_record(AB_STATE "/applied",buf,98) || buf[32]!=' ' || buf[97]!='\n' ||
        strspn(buf,HEX)!=32 || strspn(buf+33,HEX)!=64) return -1;
    buf[32]=buf[97]=0;
    strcpy(batch,buf);
    strcpy(digest,buf+33);
    return 0;
}

static int save(const char *dir,const char *leaf,const char *buf)
{
    char tmp[320],name[320];
    snprintf(tmp,sizeof(tmp),"%s/.receipt.XXXXXX",dir);
    snprintf(name,sizeof(name),"%s/%s",dir,leaf);
    int fd=mkstemp(tmp);
    if (fd<0) return -1;
    size_t len=strlen(buf);
    int ok=write(fd,buf,len)==(ssize_t)len && !fsync(fd);
    if (close(fd) || !ok || rename(tmp,name)) {
        unlink(tmp);
        return -1;
    }
    return sync_dir(dir);
}

static int live_release(const struct ab_live *l,const struct ab_release *r)
{
    return l->active<2 && ab_uuid(l->id) && l->serial==r->serial &&
           !strcmp(l->batch,r->batch);
}

int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *hash)
{
    struct ab_txn t;
    if (r->version!=2 || !live_release(l,r) || !private_dir(AB_STATE) || ab_txn_read(AB_STATE,&t) ||
        !ab_txn_matches(&t,r) ||
        (strcmp(t.purpose,"mirror") && strcmp(t.purpose,"repair")) ||
        strcmp(t.config_sha256,hash)) return -1;
    /* Only this source can attest that its complete copy returned.
     * A staged standby carries no peer-boot or copy receipt. */
    char ctrl[17];
    if (t.source!='a'+l->active || strcmp(t.phase,"complete") ||
        (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) ||
        !ab_factory_slots(l->control,t.source) || l->control[8*l->active+5]!='1')
        return -1;
    strcpy(ctrl,l->control);
    ctrl[8*l->active+3]='0';
    return strcmp(ctrl,t.control) ? -1 : 0;
}

static int seed_package(const char *seed,const struct ab_package *p,
                        const struct ab_release *prev,const struct ab_txn *t)
{
    char dir[256],state[256],buf[99];
    if (p->r.version!=2 || prev->version!=2 || !private_dir(AB_STATE) ||
        !ab_txn_matches(t,&p->r) || !ab_factory_seed(t) ||
        (strcmp(t->purpose,"upgrade") && !same(&p->r,prev)))
        return -1;
    for (int i=0;i<2;i++) {
        snprintf(dir,sizeof(dir),"%s/%s",seed,i?"work":"upper");
        if (mkdir(dir,0755) || chmod(dir,0755)) return -1;
    }
    snprintf(state,sizeof(state),"%s/rg-ab",seed);
    if (mkdir(state,0700) || ab_txn_write(state,t)) return -1;
    snprintf(dir,sizeof(dir),"%s/rg-ab/previous",seed);
    if (freeze(AB_CURRENT,dir,prev,NULL)) return -1;
    snprintf(dir,sizeof(dir),"%s/rg-ab/current",seed);
    if (!p->source || freeze(p->source,dir,&p->r,&p->f)) return -1;
    snprintf(dir,sizeof(dir),"%s/upper",seed);
    if (config_restore(dir,t->config_sha256)) return -1;
    snprintf(buf,sizeof(buf),"%s %s\n",t->batch,t->config_sha256);
    if (save(state,"applied",buf)) return -1;
    /* mount_overlay deletes the contents of an uninitialized UBIFS. */
    snprintf(dir,sizeof(dir),"%s/.fs_state",seed);
    return symlink("2",dir);
}

int ab_stage(const struct ab_package *p,const struct ab_release *prev,
             const struct ab_txn *t,char path[256],char hash[65])
{
    char tmp[]=TMP,seed[128],media[128],digest[65];
    path[0]=0;
    if (!mkdtemp(tmp)) return -1;
    snprintf(seed,sizeof(seed),"%s/seed",tmp);
    snprintf(media,sizeof(media),"%s/media",tmp);
    snprintf(path,256,"%s.ubi",tmp);
    unsigned i=t->target=='b';
    /* ab_capture reuses the operation's first archive, so the seed, restore
     * and this check all see the same bytes even if /etc changed. */
    int rc=mkdir(seed,0700) || ab_capture(digest) || strcmp(digest,t->config_sha256) ||
           seed_package(seed,p,prev,t) ||
           ab_materialize(&p->r.slots[i],p->f.fd[i][14],seed,media,hash) || link(media,path);
    if (cleanup(tmp) || rc) {
        if (!rc) unlink(path);
        path[0]=0;
        return -1;
    }
    return 0;
}
