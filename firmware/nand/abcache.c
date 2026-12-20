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
#define RECEIPT AB_STATE "/receipt"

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
    if (!strcmp(path,AB_DROP)) {
        if (!private_dir("/tmp/rg-ab")) return -1;
    } else if ((strcmp(path,AB_CURRENT) && strcmp(path,AB_NEW)) || !private_dir(AB_STATE))
        return -1;
    return verified(path,p);
}

int ab_previous(struct ab_release *r)
{
    return private_dir(AB_STATE) ? ab_verify_manifest(AB_PRIOR,AB_KEY,r) : -1;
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
    unsigned count=files && r->version==2 ? 3 : 2;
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

int ab_incoming(const struct ab_package *p)
{
    char tmp[]=AB_STATE "/.freeze.XXXXXX",dest[256];
    struct stat st;
    if (!p->source || !private_dir(AB_STATE) ||
        (!strcmp(p->source,AB_DROP) && !private_dir("/tmp/rg-ab")) ||
        !lstat(AB_NEW,&st) || errno!=ENOENT || !mkdtemp(tmp)) return -1;
    snprintf(dest,sizeof(dest),"%s/incoming",tmp);
    int rc=freeze(p->source,dest,&p->r,&p->f) || sync_dir(tmp) ||
           rename(dest,AB_NEW);
    return cleanup(tmp) || rc || sync_dir(AB_STATE) ? -1 : 0;
}

static int config(const char *action,const char *dir,char digest[65])
{
    int f[2],status;
    if (pipe2(f,O_CLOEXEC)) return -1;
    pid_t pid=fork();
    if (!pid) {
        close(f[0]);
        if (dup2(f[1],STDOUT_FILENO)<0) _exit(126);
        char *args[]={AB_CONFIG,(char *)action,(char *)dir,NULL};
        char *env[]={"PATH=/rom/bin:/rom/sbin:/rom/usr/bin:/rom/usr/sbin",NULL};
        execve(AB_CONFIG,args,env);
        _exit(127);
    }
    close(f[1]);
    char line[66];
    size_t len=0;
    while (len<sizeof(line)) {
        ssize_t n=read(f[0],line+len,sizeof(line)-len);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {
            if (n<0) len=0;
            break;
        }
        len+=n;
    }
    close(f[0]);
    if (pid<0) return -1;
    while (waitpid(pid,&status,0)<0)
        if (errno!=EINTR) return -1;
    if (!WIFEXITED(status) || WEXITSTATUS(status) || len!=65 ||
        line[64]!='\n' || strspn(line,HEX)!=64 || !private_dir(dir)) return -1;
    memcpy(digest,line,64);
    digest[64]=0;
    return 0;
}

int ab_capture(char out[65])
{
    char tmp[]=TMP,dir[256];
    if (!mkdtemp(tmp)) return -1;
    snprintf(dir,sizeof(dir),"%s/config",tmp);
    int rc=config("export",dir,out);
    return cleanup(tmp) || rc ? -1 : 0;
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

// slot, boot UUID, batch, manifest SHA256, configuration SHA256, LF
enum { RECORD=202 };

static int record(char buf[RECORD+1],char slot,const char *id,
                  const struct ab_release *r,const char *hash)
{
    if (!ab_uuid(id) || strlen(hash)!=64 || strspn(hash,HEX)!=64) return -1;
    return snprintf(buf,RECORD+1,"%c %s %s %s %s\n",slot,id,r->batch,
                    r->manifest_sha256,hash)==RECORD ? 0 : -1;
}

static int save(const char *dir,const char *leaf,const char *buf)
{
    char tmp[320],name[320];
    snprintf(tmp,sizeof(tmp),"%s/.receipt.XXXXXX",dir);
    snprintf(name,sizeof(name),"%s/%s",dir,leaf);
    int fd=mkstemp(tmp);
    if (fd<0) return -1;
    int ok=write(fd,buf,RECORD)==RECORD && !fsync(fd);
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

int ab_receipt(const struct ab_live *l,const struct ab_release *r,const char *hash)
{
    char buf[RECORD+1];
    if (!private_dir(AB_STATE) || !live_release(l,r) || l->rollback ||
        (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) ||
        memcmp(l->control+8*l->active+4,"0100",4) ||
        record(buf,'a'+l->active,l->id,r,hash)) return -1;
    // A failed repair preparation must not invalidate a completed source.
    struct ab_txn prior;
    if (!ab_txn_read(AB_STATE,&prior) && prior.source==(char)('a'+l->active) &&
        !strcmp(prior.phase,"complete") && ab_txn_matches(&prior,r)) {
        char old[RECORD+1],expected[RECORD+1];
        if (record(expected,prior.source,prior.boot_id,r,prior.config_sha256)) return -1;
        if (!read_record(RECEIPT,old,RECORD) && !memcmp(old,expected,RECORD)) {
            if (save(AB_STATE,"receipt.previous",old)) return -1;
        } else if (read_record(RECEIPT ".previous",old,RECORD) ||
                   memcmp(old,expected,RECORD)) return -1;
    }
    return save(AB_STATE,"receipt",buf);
}

static int receipt_matches(const char *name,char slot,const char *id,const struct ab_release *r,
                           const char *hash,char buf[RECORD+1])
{
    char expected[RECORD+1];
    return record(expected,slot,id,r,hash) || read_record(name,buf,RECORD) ||
           memcmp(expected,buf,RECORD) ? -1 : 0;
}

int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *hash)
{
    struct ab_txn t;
    char buf[RECORD+1];
    if (!live_release(l,r) || !private_dir(AB_STATE) || ab_txn_read(AB_STATE,&t) ||
        !ab_txn_matches(&t,r) ||
        (strcmp(t.purpose,"mirror") && strcmp(t.purpose,"repair")) ||
        strcmp(t.config_sha256,hash)) return -1;
    if (r->version==2) {
        /* Only this source can attest that its complete copy returned.
         * A staged standby carries no peer-boot or copy receipt. */
        char ctrl[17];
        if (l->rollback || t.source!='a'+l->active || strcmp(t.phase,"complete") ||
            (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) ||
            !ab_factory_slots(l->control,t.source) || l->control[8*l->active+5]!='1')
            return -1;
        strcpy(ctrl,l->control);
        ctrl[8*l->active+3]='0';
        return strcmp(ctrl,t.control) ? -1 : 0;
    }
    if (!strcmp(t.boot_id,l->id)) return -1;
    if (t.source==(char)('a'+l->active)) {
        if (l->rollback || (strcmp(t.phase,"pending") && strcmp(t.phase,"complete")))
            return -1;
        if (!strcmp(l->state,"pending")) {
            const char *self=l->control+8*l->active;
            const char *other=l->control+8*(1-l->active);
            const char *old=!strcmp(t.phase,"pending") ?
                (l->active?"0f0500000e000100":"0e0001000f050000") :
                (l->active?"0e0001000f000100":"0f0001000e000100");
            if (strcmp(t.control,old) || memcmp(other,"0e000100",8) ||
                (memcmp(self,"0f050000",8) && memcmp(self,"0f060000",8)))
                return -1;
        } else if (strcmp(l->state,"confirmed") ||
                   memcmp(l->control+4,"0100",4) || memcmp(l->control+12,"0100",4))
            return -1;
        if (!receipt_matches(RECEIPT,t.source,t.boot_id,r,hash,buf)) return 0;
        return !strcmp(t.phase,"complete") ?
            receipt_matches(RECEIPT ".previous",t.source,t.boot_id,r,hash,buf) : -1;
    }
    return receipt_matches(AB_STATE "/peer",t.source,t.boot_id,r,hash,buf);
}

static int seed_package(const char *seed,const struct ab_package *p,
                        const struct ab_release *prev,const struct ab_txn *t)
{
    char dir[256],state[256],digest[65],buf[RECORD+1];
    int upgrade=!strcmp(t->purpose,"upgrade");
    int factory=p->r.version==2;
    if (!private_dir(AB_STATE) || !ab_txn_matches(t,&p->r) ||
        (factory ? !ab_factory_seed(t) :
         (strcmp(t->phase,"pending") ||
          strcmp(t->control,t->target=='a'?"0f0500000e000100":"0e0001000f050000"))) ||
        (upgrade ? (!factory && p->r.serial<=prev->serial) :
         (!same(&p->r,prev) || (strcmp(t->purpose,"mirror") && strcmp(t->purpose,"repair")))))
        return -1;
    for (int i=0;i<2;i++) {
        snprintf(dir,sizeof(dir),"%s/%s",seed,i?"work":"upper");
        if (mkdir(dir,0755) || chmod(dir,0755)) return -1;
    }
    snprintf(state,sizeof(state),"%s/rg-ab",seed);
    if (mkdir(state,0700) || ab_txn_write(state,t)) return -1;
    if (!upgrade && !factory && (receipt_matches(RECEIPT,t->source,t->boot_id,prev,t->config_sha256,buf) ||
                     save(state,"peer",buf))) return -1;
    snprintf(dir,sizeof(dir),"%s/rg-ab/previous",seed);
    if (freeze(AB_CURRENT,dir,prev,NULL)) return -1;
    snprintf(dir,sizeof(dir),"%s/rg-ab/current",seed);
    const char *source=factory ? p->source : (upgrade?AB_NEW:AB_CURRENT);
    if (!source || freeze(source,dir,&p->r,&p->f)) return -1;
    snprintf(dir,sizeof(dir),"%s/rg-ab/config",seed);
    if (config("export",dir,digest) || strcmp(digest,t->config_sha256) ||
        config("check",dir,digest) || strcmp(digest,t->config_sha256)) return -1;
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
    int rc=mkdir(seed,0700) || seed_package(seed,p,prev,t) ||
           ab_materialize(&p->r.slots[i],p->f.fd[i][14],seed,media,hash) ||
           ab_capture(digest) || strcmp(digest,t->config_sha256) || link(media,path);
    if (cleanup(tmp) || rc) {
        if (!rc) unlink(path);
        path[0]=0;
        return -1;
    }
    return 0;
}
