// SPDX-License-Identifier: GPL-2.0-only
/* Separate, per-run field tool. The normal rg-ab binary never exposes these
 * transitions. Share the model-8 hardware, locking inode and NAND checks. */
#include "abio.c"
#include <signal.h>
#include <sys/file.h>
#include <sys/vfs.h>
#include <linux/magic.h>
#include <mbedtls/sha256.h>
#include <zlib.h>

struct peer_input {
    const char *name, *wire_sha, *raw_sha;
    unsigned wire_bytes, raw_bytes;
};
#include "medpeer-pins.h"

enum action { CHECK_STAGE, STAGE, ARM, CHECK_RESTORE, RESTORE, FINISH, REARM, RESTAGE };
static const char *const commands[]={
    "check-stage","stage","arm","check-restore","restore","finish","rearm","restage"
};
static const char original[]="0f0001000e000100";
static const char pending[]="0e0001000f050000";
static const unsigned original_order[]={ROOT,SIG,BOOT};
static const unsigned restore_order[]={ROOT,BOOT};
static image_t misc;
static struct ab_release release;
static const char *evidence_dir=PEER_DIRECTORY;

static int restored_boot(const struct ab_live *l)
{
    /* LK can count the confirmed A boot. B must have exhausted the final
     * unconfirmed attempt; never accept another guest or pending A. */
    return strcmp(l->id,PEER_SOURCE_BOOT) && !strcmp(l->state,"recovery") &&
           !strncmp(l->control,"0f0",3) && l->control[3]>='0' && l->control[3]<='5' &&
           !strcmp(l->control+4,"01000e060000");
}

static void interlocked(void)
{
    DIR *dir=opendir("/etc/rc.d");
    CHECK(dir);
    for (;;) {
        errno=0;
        struct dirent *e=readdir(dir);
        if (!e) { CHECK(!errno && !closedir(dir)); break; }
        const char *n=e->d_name;
        CHECK(!((n[0]=='S' || n[0]=='K') && strlen(n)==8 &&
                n[1]>='0' && n[1]<='9' && n[2]>='0' && n[2]<='9' && !strcmp(n+3,"rg-ab")));
    }
    /* Match the resident manager's idle() under its writer lock. A trial
     * never inherits the standard sysupgrade exceptions. */
    const char *const busy[]={
        "/tmp/rg500l-download-started","/tmp/rg500l-visit-started","/tmp/rg500l-returnb-started",
        "/tmp/sysupgrade.tgz","/sysupgrade.tgz","/tmp/sysupgrade","/tmp/rgfull",
        "/tmp/rg500l-upgrade","/tmp/rg500l-full","/tmp/rg500l-confirm-failed",
        "/etc/rg500l-restore.running","/etc/rg500l-restore.failed"
    };
    for (unsigned i=0;i<sizeof(busy)/sizeof(*busy);i++) {
        struct stat st;
        CHECK(lstat(busy[i],&st)<0 && errno==ENOENT);
    }
}

static int private_stage(void)
{
    int fd=open(evidence_dir,O_RDONLY|O_DIRECTORY|SAFE);
    struct stat st; struct statfs fs;
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFDIR|0700) && !st.st_uid &&
          !fstatfs(fd,&fs) && fs.f_type==TMPFS_MAGIC);
    return fd;
}

static void digest_hex(const unsigned char sum[32],char hex[65])
{
    for (unsigned i=0;i<32;i++) snprintf(hex+2*i,3,"%02x",sum[i]);
}

static void read_misc(const struct ab_live *l)
{
    int fd=open_misc(O_RDONLY);
    CHECK(pread(fd,misc,sizeof(misc),0)==sizeof(misc));
    check_ecc(fd);
    CHECK(!close(fd));
    CHECK(!memcmp(misc[0]+HEAD,"\0AB0\xff\xff\xff\xff",8));
    unsigned char actual[8];
    memcpy(actual,misc[0]+HEAD+8,sizeof(actual));
    char control[17];
    for (unsigned i=0;i<8;i++) snprintf(control+2*i,3,"%02x",actual[i]);
    CHECK(!strcmp(l->control,control));
    for (unsigned i=0;i<COPIES;i++) {
        CHECK(!memcmp(misc[0]+HEAD,misc[i]+HEAD,32));
    }
    /* LK may change the eight control bytes. Every other byte in all four
     * full eraseblocks must still match the authenticated source capture. */
    const unsigned char settled[]={15,0,1,0,14,0,1,0};
    for (unsigned i=0;i<COPIES;i++) {
        memcpy(misc[i]+HEAD+8,settled,8);
        CHECK(crc32(0,misc[i],BLOCK)==peer_misc_crc[i]);
    }
    unsigned char sum[32]; char hex[65];
    CHECK(!mbedtls_sha256((unsigned char *)misc,sizeof(misc),sum,0));
    digest_hex(sum,hex);
    CHECK(!strcmp(hex,PEER_MISC_SHA));
    for (unsigned i=0;i<COPIES;i++) memcpy(misc[i]+HEAD+8,actual,8);
}

static void authenticate(struct ab_live *l,enum action action,const char *id)
{
    CHECK(!ab_live_read(l) && !l->active && l->serial==38 && !strcmp(l->id,id) &&
          !strcmp(l->batch,PEER_BATCH) && !ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&release) &&
          !strcmp(release.manifest_sha256,PEER_RELEASE_SHA) && !ab_check_seed(l,&release));
    if (action<=ARM) {
        struct ab_txn txn;
        CHECK(!strcmp(id,PEER_SOURCE_BOOT) && !strcmp(l->state,"confirmed") &&
              !strcmp(l->control,original) && !ab_txn_read(AB_STATE,&txn) &&
              ab_txn_matches(&txn,&release));
        if (!strcmp(txn.phase,"complete")) {
            CHECK(txn.source=='a' && txn.target=='b' &&
                  !ab_peer_receipt(l,&release,txn.config_sha256));
        } else {
            /* A may be the verified standby produced by B's completed repair.
             * Use the resident seed contract, not a fabricated mirror receipt. */
            CHECK(!strcmp(txn.phase,"standby") && txn.source=='b' && txn.target=='a' &&
                  !strcmp(txn.control,"0e0001000f000100") &&
                  ab_seed_mode(&txn,&release,'a',l->id,l->control));
        }
    } else {
        CHECK(restored_boot(l));
        if (action==REARM || action==RESTAGE)
            CHECK(PEER_REARM_BOOT[0] && !strcmp(l->id,PEER_REARM_BOOT));
    }
    interlocked();
    detached(1);
    read_misc(l);
}

static void marker(int dir,const char *name,int create,const struct ab_live *l)
{
    char record[160],data[160];
    int n=snprintf(record,sizeof(record),"%s %s\n",l->id,PEER_RUN_SHA);
    CHECK(n>0 && n<(int)sizeof(record));
    int fd=openat(dir,name,(create?O_WRONLY|O_CREAT|O_EXCL:O_RDONLY)|SAFE,0600);
    struct stat st;
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) && !st.st_uid && st.st_nlink==1);
    if (create) CHECK(write(fd,record,n)==n && !fsync(fd));
    else CHECK(read(fd,data,sizeof(data))==n && !memcmp(data,record,n));
    CHECK(!close(fd));
}

static int marker_present(int dir,const char *name)
{
    struct stat st;
    if (!fstatat(dir,name,&st,AT_SYMLINK_NOFOLLOW)) return 1;
    CHECK(errno==ENOENT);
    return 0;
}

static int source(int dir,const struct peer_input *in,unsigned capacity)
{
    struct stat st;
    CHECK(in->raw_bytes && in->raw_bytes<=capacity && in->wire_bytes);
    int fd=openat(dir,in->name,O_RDONLY|SAFE);
    char hash[65];
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) && !st.st_uid &&
          st.st_nlink==1 && st.st_size==in->wire_bytes &&
          !ab_sha256_fd(fd,in->wire_bytes,hash) && !strcmp(hash,in->wire_sha));
    return fd;
}

/* The private host backup remains compressed in target tmpfs. Authenticate
 * the complete uncompressed input before the first erase. Consume the same
 * pinned, unchanged descriptor during programming. No post-write NAND read. */
static void consume(const struct source *src,const struct peer_input *in,int target,unsigned capacity)
{
    CHECK(lseek(src->fd,0,SEEK_SET)==0);
    int copy=dup(src->fd);
    CHECK(copy>=0);
    gzFile stream=gzdopen(copy,"rb");
    CHECK(stream);
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    unsigned end=target<0 ? in->raw_bytes : capacity;
    for (unsigned off=0;off<end;off+=BLOCK) {
        unsigned n=off<in->raw_bytes ? in->raw_bytes-off : 0;
        if (n>BLOCK) n=BLOCK;
        if (n) {
            CHECK(gzread(stream,buf,n)==(int)n && !mbedtls_sha256_update(&ctx,buf,n));
            memset(buf+n,255,(PAGE-n%PAGE)%PAGE);
        }
        if (target>=0) {
            unchanged(src);
            int64_t pos=off;
            struct erase_info_user erase={off,BLOCK};
            CHECK(!ioctl(target,MEMGETBADBLOCK,&pos) && !ioctl(target,MEMERASE,&erase));
            for (unsigned j=0;j<n;j+=PAGE)
                if (memcmp(buf+j,blank,PAGE)) CHECK(pwrite(target,buf+j,PAGE,off+j)==PAGE);
        }
    }
    unsigned char sum[32],extra; char hex[65];
    CHECK(gzread(stream,&extra,1)==0 && gzeof(stream) && gzclose(stream)==Z_OK &&
          !mbedtls_sha256_finish(&ctx,sum));
    mbedtls_sha256_free(&ctx);
    digest_hex(sum,hex);
    CHECK(!strcmp(hex,in->raw_sha));
}

static void check_original(const struct ab_live *l,unsigned i)
{
    unsigned idx=original_order[i];
    int fd=nand_open(l,1,idx,O_RDONLY);
    char hash[65];
    CHECK(!ab_sha256_fd(fd,ab_expected[1][idx].capacity,hash) && !strcmp(hash,peer_original_sha[i]));
    check_ecc(fd);
    CHECK(!close(fd));
}

static void program_images(enum action action,int dir,const struct ab_live *l)
{
    int stage=action==STAGE || action==CHECK_STAGE || action==RESTAGE;
    int write_images=action==STAGE || action==RESTORE || action==RESTAGE;
    const struct peer_input *inputs=stage?peer_stage:peer_restore;
    unsigned count=stage?1:2;
    int files[2],devices[2];
    struct source pinned[2];
    if (action==RESTAGE) {
        /* The old trial is still installed. Consume this attempt before opening the replacement. */
        CHECK(!marker_present(dir,"rearm.started") && !marker_present(dir,"restage.complete"));
        marker(dir,"restage.started",1,l);
    } else if (stage) {
        for (unsigned i=0;i<3;i++) check_original(l,i);
    } else {
        check_original(l,1);
    }
    for (unsigned i=0;i<count;i++) {
        unsigned index=stage?BOOT:restore_order[i];
        unsigned capacity=ab_expected[1][index].capacity;
        files[i]=source(dir,inputs+i,capacity);
        struct stat st;
        CHECK(!fstat(files[i],&st));
        pinned[i]=(struct source){.fd=files[i],.length=inputs[i].wire_bytes,.ctime=st.st_ctim};
        consume(pinned+i,inputs+i,-1,capacity);
        unchanged(pinned+i);
        devices[i]=nand_open(l,1,index,write_images?O_RDWR:O_RDONLY);
    }
    if (write_images && action!=RESTAGE) marker(dir,stage?"stage.started":"restore.started",1,l);
    for (unsigned i=0;i<count;i++) {
        unsigned index=stage?BOOT:restore_order[i];
        if (write_images) {
            fresh(l);
            interlocked();
            detached(1);
            unchanged(pinned+i);
            dprintf(STDOUT_FILENO,"writing mtd%u\n",ab_expected[1][index].mtd);
            consume(pinned+i,inputs+i,devices[i],ab_expected[1][index].capacity);
            check_ecc(devices[i]);
        }
        CHECK(!close(devices[i]));
        if (write_images) {
            CHECK(!syscall(SYS_sync));
            dprintf(STDOUT_FILENO,"synced mtd%u\n",ab_expected[1][index].mtd);
        }
        unchanged(pinned+i);
        CHECK(!close(files[i]));
    }
    if (action==RESTAGE) {
        marker(dir,"restage.completing",1,l);
        CHECK(!renameat(dir,"restage.completing",dir,"restage.complete"));
    } else if (write_images) marker(dir,stage?"stage.complete":"restore.complete",1,l);
}

/* read_misc() has already authenticated all four complete eraseblocks under
 * the common lock. Program that held snapshot in descending order. A power
 * loss between copies is not atomic. Never reread, retry or repair here. */
static void write_misc_copies(void)
{
    for (int i=COPIES-1;i>=0;i--) {
        dprintf(STDOUT_FILENO,"writing misc copy %d\n",i);
        int fd=open_misc(O_RDWR);
        MUTATE_SLOT(misc[i]);
        struct erase_info_user erase={.start=(unsigned)i*BLOCK,.length=BLOCK};
        CHECK(!ioctl(fd,MEMERASE,&erase));
        for (unsigned j=0;j<BLOCK;j+=PAGE) {
            if (memcmp(misc[i]+j,blank,PAGE)) {
                off_t at=(off_t)i*BLOCK+j;
                CHECK(pwrite(fd,misc[i]+j,PAGE,at)==PAGE);
            }
        }
        check_ecc(fd);
        CHECK(!close(fd) && !syscall(SYS_sync));
        dprintf(STDOUT_FILENO,"synced misc copy %d\n",i);
    }
}

static void select_next(int dir,enum action action,const struct ab_live *l)
{
    const char *next=action==FINISH?original:pending;
    if (action==REARM) {
        /* The retained trial can be armed directly. An attempted replacement must have finished. */
        if (marker_present(dir,"restage.started")) {
            marker(dir,"restage.started",0,l);
            marker(dir,"restage.complete",0,l);
        } else CHECK(!marker_present(dir,"restage.complete"));
        marker(dir,"rearm.started",1,l);
    } else {
        marker(dir,action==ARM?"stage.complete":"restore.complete",0,l);
        marker(dir,action==ARM?"arm.started":"finish.started",1,l);
    }
    fresh(l);
    interlocked();
    read_misc(l);
    for (unsigned i=0;i<8;i++) {
        char x[3]={next[2*i],next[2*i+1],0};
        replacement[i]=(unsigned char)strtoul(x,NULL,16);
    }
    write_misc_copies();
    dprintf(STDOUT_FILENO,"expected misc control %s -> %s\n",l->control,next);
}

static void run_action(int dir,enum action action,const char *id)
{
    struct ab_live l;
    authenticate(&l,action,id);
    if (action==ARM || action==FINISH || action==REARM) select_next(dir,action,&l);
    else program_images(action,dir,&l);
}

static void shield_terminal(void)
{
    const int signals[]={SIGHUP,SIGINT,SIGTERM,SIGPIPE};
    for (unsigned i=0;i<sizeof(signals)/sizeof(*signals);i++)
        CHECK(signal(signals[i],SIG_IGN)!=SIG_ERR);
}

int main(int argc,char **argv)
{
    CHECK(argc==3 && geteuid()==0 && ab_uuid(argv[2]));
    unsigned op=0;
    while (op<sizeof(commands)/sizeof(*commands) && strcmp(argv[1],commands[op])) op++;
    CHECK(op<sizeof(commands)/sizeof(*commands));
    umask(077);
    shield_terminal();
    int lock=open(AB_LOCK,O_RDWR|SAFE);
    struct stat st;
    struct flock gate={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    CHECK(lock>=0 && !fstat(lock,&st) && st.st_mode==(S_IFREG|0600) && !st.st_uid &&
          st.st_nlink==1 && !fcntl(lock,F_SETLK,&gate) && !flock(lock,LOCK_EX|LOCK_NB));
    int dir=private_stage();
    run_action(dir,(enum action)op,argv[2]);
    CHECK(!close(dir) && !close(lock));
    dprintf(STDOUT_FILENO,"med-peer %s complete\n",commands[op]);
    return 0;
}
