// SPDX-License-Identifier: GPL-2.0-only
/* One boot-bound install from the pinned serial-nine recovery. No generic
 * partition, slot, payload name, control value or destination arguments. */
#define main rg_ab_manager_main
#include "abmanager.c"
#undef main
#include "abio.c"
#include <linux/fs.h>
#include "abresident-input.h"

#undef CHECK
#define CHECK(x) do { if (!(x)) { \
    dprintf(2,"RG-RESIDENT9 stopped at line %d; do not retry\n",__LINE__); _exit(1); \
} } while (0)
#include "abfield9.h"

#define FIELD_STARTED "/tmp/rg-probetrial9.started"
/* The completed business VLAN trials left this signed RAM boot in A. */
#define FIELD_BOOT_A "ebf3499e7c9e9a820699a5950b31c029d93dc832a55f371bad960c0c31fd77d7"

static dev_t stage(void)
{
    static const char prefix[]="/tmp/rg-resident9.";
    char cwd[sizeof(prefix)+6];
    struct stat s,tmp;
    CHECK(getcwd(cwd,sizeof(cwd)) && !strncmp(cwd,prefix,sizeof(prefix)-1) &&
          strlen(cwd)==sizeof(prefix)-1+6 &&
          strspn(cwd+sizeof(prefix)-1,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")==6);
    CHECK(!stat(".",&s) && s.st_mode==(S_IFDIR|0700) && !s.st_uid &&
          !stat("/tmp",&tmp) && s.st_dev==tmp.st_dev);
    return s.st_dev;
}

static struct source input(const struct ab_region *r,int root,dev_t tmp)
{
    int fd=open(r->name,O_RDONLY|SAFE);
    struct stat st;
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_dev==tmp && !fcntl(fd,F_SETLEASE,F_RDLCK));
    return file_source(fd,r,root,root?AB_RESIDENT_MEDIA:r->sha256);
}

static void check_target(const struct ab_live *l,const struct ab_release *old,const struct ab_slot *a)
{
    char hash[65];
    for (int j=0;j<16;j++) {
        const struct ab_region *r=&a->regions[j], *prior=&old->slots[0].regions[j];
        int fd=nand_open(l,0,j,O_RDONLY);
        if (j==ROOT) {
            /* The previous RAM trials replaced only boot_a. Reject an
             * unrecognized installed root or a damaged volume table. */
            CHECK(!ab_check_installed(&old->slots[0],fd));
        } else if (j==SIG) {
            CHECK(!ab_sha256_fd(fd,prior->length,hash) && !strcmp(hash,prior->sha256));
            for (unsigned off=prior->length;off<prior->capacity;) {
                unsigned n=prior->capacity-off;
                if (n>BLOCK) n=BLOCK;
                CHECK(pread(fd,buf,n,off)==n && buf[0]==255 && !memcmp(buf,buf+1,n-1));
                off+=n;
            }
        } else {
            /* A clone in an ordinary OTA would rewrite a raw bank. This
             * installer can keep that bank only if its bytes already match. */
            CHECK(j==BOOT || (r->kind==AB_CLONE && prior->kind==AB_PINNED &&
                  !strcmp(r->sha256,prior->sha256)));
            CHECK(!ab_sha256_fd(fd,r->capacity,hash) && !strcmp(hash,j==BOOT?FIELD_BOOT_A:r->sha256));
        }
        check_ecc(fd);
        CHECK(!close(fd));
    }
}

static void install_a(const struct ab_live *l,const struct ab_release *old,int commit)
{
    dev_t tmp=stage();
    struct ab_release next;
    CHECK(!ab_verify_manifest("target",AB_KEY,&next) && next.version==2 &&
          next.serial>=AB_RESIDENT_MIN && !strcmp(next.manifest_sha256,AB_RESIDENT_PIN) &&
          strcmp(next.batch,old->batch) && !ab_check_endc(next.endc));
    struct ab_slot *a=&next.slots[0];
    detached(0);
    check_target(l,old,a);

    /* Authenticate all three sources before the first erase. The separate
     * read descriptions pin their leases even after program consumes an fd. */
    struct source sources[3];
    int leases[3];
    for (int j=ROOT;j>=BOOT;j--) {
        struct source src=input(&a->regions[j],j==ROOT,tmp);
        sources[j-BOOT]=src;
        leases[j-BOOT]=fcntl(src.fd,F_DUPFD_CLOEXEC,3);
        CHECK(leases[j-BOOT]>=0);
    }
    a->regions[ROOT].length=sources[ROOT-BOOT].length;
    strcpy(a->regions[ROOT].sha256,AB_RESIDENT_MEDIA);
    CHECK(!ab_check_template(a,sources[ROOT-BOOT].fd));
    fresh(l);
    CHECK(idle() && clear_path(FIELD_STARTED));
    if (commit) {
        CHECK(!protect_writer());
        int marker=open(FIELD_STARTED,O_WRONLY|O_CREAT|O_EXCL|SAFE,0600);
        CHECK(marker>=0 && dprintf(marker,"%s %s\n",l->id,next.manifest_sha256)>0 && !close(marker));
    }
    for (int j=ROOT;j>=BOOT;j--) {
        struct source *src=&sources[j-BOOT];
        unchanged(src);
        CHECK(fcntl(src->fd,F_GETLEASE)==F_RDLCK);
        if (commit) {
            fresh(l);
            detached(0);
            program(nand_open(l,0,j,O_RDWR),src,a->regions[j].capacity);
        } else {
            CHECK(!close(src->fd));
        }
    }
    for (int i=0;i<3;i++) CHECK(fcntl(leases[i],F_GETLEASE)==F_RDLCK);
    if (commit) CHECK(idle() && !ab_control(l,AB_RESIDENT_TRIAL));
    for (int i=0;i<3;i++) CHECK(!close(leases[i]));
}

int main(int argc,char **argv)
{
    if (argc!=3 || geteuid() || getpid()==1 || !ab_uuid(argv[2]) || strcmp(argv[2],AB_RESIDENT_SOURCE))
        return 1;
    int commit=!strcmp(argv[1],"commit");
    if (!commit && strcmp(argv[1],"check")) return 1;
    CHECK(signal(SIGCHLD,SIG_DFL)!=SIG_ERR && signal(SIGIO,SIG_IGN)!=SIG_ERR);
    umask(077);
    CHECK(readonly_preflight());
    int lock=slot_lock(WRITER,0,0);
    CHECK(lock>=0 && idle() && clear_path(FIELD_STARTED));
    struct ab_live live;
    struct ab_release old;
    CHECK(!ab_live_read(&live));
    recovery(&live,argv[2]);
    check_release(&live,&old);
    install_a(&live,&old,commit);
    CHECK(!close(lock));
    CHECK(dprintf(1,"RG-RESIDENT9 %s %s %s %s\n",argv[1],live.id,AB_RESIDENT_PIN,
                  commit?AB_RESIDENT_TRIAL:live.control)>0);
    return 0;
}
