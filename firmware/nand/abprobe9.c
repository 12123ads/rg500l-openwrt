// SPDX-License-Identifier: GPL-2.0-only
/* Standalone field instrument. Keep the manager's writer lock and the NAND
 * primitives private to their original translation units in production.
 * This binary links only the sections needed for the two fixed operations. */
#define main rg_ab_manager_main
#include "abmanager.c"
#undef main
#include "abio.c"
#include <linux/fs.h>

#define PROBE_IMAGE "709544c44550cdae6cfac1f867c232eafdc5a8100aa9cc7ae31f251a454b1d5d"
/* Hash the whole 32 MiB boot_a, including the erased tail. */
#define EARLY_RA_NAND "a70a41ed078a0017e6d276b3bc36fb29adaaa0f6a53f39708ce34b19615ce89f"
#define PROBE_NAND "3e9289170f437a35c8ee3a28a7f91c54ebcb461acbd1e241dd89bb103e3fa4d3"
#define TRY_A "0f0500000e000100"
#define PROBE_STARTED "/tmp/rg-probetrial9.started"
enum { PROBE_BYTES = 13813376 };

#undef CHECK
#define CHECK(x) do { if (!(x)) { \
    dprintf(2,"RG-ABPROBE9 stopped at line %d; do not retry\n",__LINE__); _exit(1); \
} } while (0)

#include "abfield9.h"

static struct source candidate(void)
{
    static const char prefix[]="/tmp/rg-probetrial9.";
    char cwd[sizeof(prefix)+6];
    struct stat dir,tmp,st;
    CHECK(getcwd(cwd,sizeof(cwd)) && !strncmp(cwd,prefix,sizeof(prefix)-1) &&
          strlen(cwd)==sizeof(prefix)-1+6 &&
          strspn(cwd+sizeof(prefix)-1,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")==6);
    CHECK(!stat(".",&dir) && dir.st_mode==(S_IFDIR|0700) && !dir.st_uid &&
          !stat("/tmp",&tmp) && dir.st_dev==tmp.st_dev);
    int fd=open("boot-verified.img",O_RDONLY|SAFE);
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_dev==dir.st_dev &&
          st.st_mode==(S_IFREG|0600) && !st.st_uid && st.st_nlink==1 && st.st_size==PROBE_BYTES);
    /* A still-open uploader must fail before any erase. Keep the read lease
     * through programming and reject a lease break before selecting A. */
    CHECK(!fcntl(fd,F_SETLEASE,F_RDLCK));
    struct ab_region image={.capacity=ab_expected[0][BOOT].capacity,.length=PROBE_BYTES};
    return file_source(fd,&image,0,PROBE_IMAGE);
}

static void check_a(const struct ab_live *l,int install)
{
    char hash[65];
    int fd=nand_open(l,0,BOOT,O_RDONLY);
    CHECK(!ab_sha256_fd(fd,ab_expected[0][BOOT].capacity,hash) &&
          !strcmp(hash,install?EARLY_RA_NAND:PROBE_NAND));
    check_ecc(fd);
    CHECK(!close(fd));
}

static void reserve(const char *boot,const char *mode)
{
    int fd=open(PROBE_STARTED,O_WRONLY|O_CREAT|O_EXCL|SAFE,0600);
    CHECK(fd>=0 && dprintf(fd,"%s %s\n",boot,mode)>0 && !close(fd));
}

int main(int argc,char **argv)
{
    if (argc!=4 || geteuid() || getpid()==1 || !ab_uuid(argv[2]))
        return 1;
    int commit=!strcmp(argv[1],"commit"),install=!strcmp(argv[3],"install");
    if ((!commit && strcmp(argv[1],"check")) || (!install && strcmp(argv[3],"reuse")))
        return 1;
    CHECK(signal(SIGCHLD,SIG_DFL)!=SIG_ERR && signal(SIGIO,SIG_IGN)!=SIG_ERR);
    umask(077);
    CHECK(readonly_preflight());
    int lock=slot_lock(WRITER,0,0);
    CHECK(lock>=0 && idle() && clear_path(PROBE_STARTED));
    struct ab_live live;
    CHECK(!ab_live_read(&live));
    recovery(&live,argv[2]);
    struct ab_release source;
    check_release(&live,&source);
    struct source src=candidate();
    check_a(&live,install);
    fresh(&live);
    detached(0);
    CHECK(idle() && fcntl(src.fd,F_GETLEASE)==F_RDLCK);
    if (commit) CHECK(!protect_writer());
    if (commit && install) {
        int lease=fcntl(src.fd,F_DUPFD_CLOEXEC,3);
        CHECK(lease>=0);
        int fd=nand_open(&live,0,BOOT,O_RDWR);
        reserve(live.id,argv[3]);
        program(fd,&src,ab_expected[0][BOOT].capacity); /* consumes both fds after sync */
        CHECK(fcntl(lease,F_GETLEASE)==F_RDLCK && !close(lease) && idle());
    } else {
        unchanged(&src);
        CHECK(!close(src.fd));
        if (commit) reserve(live.id,argv[3]);
    }
    if (commit)
        CHECK(!ab_control(&live,TRY_A));
    CHECK(!close(lock));
    CHECK(dprintf(1,"RG-ABPROBE9 %s %s %s %s %s\n",argv[1],live.id,argv[3],
                  live.control,commit?TRY_A:live.control)>0);
    return 0;
}
