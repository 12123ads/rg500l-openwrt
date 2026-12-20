// SPDX-License-Identifier: GPL-2.0-only
/* Nothing from a tar header becomes a filesystem path. */
#define _GNU_SOURCE
#include "abruntime.h"
#include "abinput.h"
#include <fcntl.h>
#include <linux/magic.h>
#include <linux/mount.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

enum { BLOCK=512 };
static const unsigned char zeros[2*BLOCK];

/* An unattached tmpfs keeps the original mount table visible to board and
 * inactive-slot checks. Closing the last descriptor (also on SIGKILL) frees
 * the entire tree. Never publish a partially extracted inbox or touch a
 * caller's /tmp/rg-ab/incoming. Bound the mount by the normal /tmp budget. */
static int private_tmpfs(void)
{
    struct statfs fs;
    if (statfs("/tmp",&fs) || fs.f_type!=TMPFS_MAGIC || !fs.f_bavail || fs.f_bsize<=0)
        return -1;
    char limit[32];
    snprintf(limit,sizeof(limit),"%llu",(unsigned long long)fs.f_bavail*fs.f_bsize);
    int ctx=syscall(SYS_fsopen,"tmpfs",FSOPEN_CLOEXEC);
    if (ctx<0) return -1;
    int root=-1;
    if (!syscall(SYS_fsconfig,ctx,FSCONFIG_SET_STRING,"mode","0700",0) &&
        !syscall(SYS_fsconfig,ctx,FSCONFIG_SET_STRING,"size",limit,0) &&
        !syscall(SYS_fsconfig,ctx,FSCONFIG_SET_FLAG,"noswap",NULL,0) &&
        !syscall(SYS_fsconfig,ctx,FSCONFIG_CMD_CREATE,NULL,NULL,0))
        root=syscall(SYS_fsmount,ctx,FSMOUNT_CLOEXEC,
                     MOUNT_ATTR_NODEV|MOUNT_ATTR_NOSUID|MOUNT_ATTR_NOEXEC);
    close(ctx);
    return root;
}

struct ustar {
    char name[100],mode[8],uid[8],gid[8],size[12],mtime[12],sum[8],type;
    char link[100],magic[6],version[2],rest[247];
};
_Static_assert(sizeof(struct ustar)==BLOCK,"USTAR header size");

static void octal(char *field,unsigned digits,unsigned value)
{
    while (digits) {
        field[--digits]='0'+(value&7);
        value>>=3;
    }
}

/* The producer sets only TarInfo.name and size. Reject every other encoding,
 * including links, paths in the prefix field, extensions and special files. */
static int member(struct ab_input *in,int dir,const char *group,const char *name,unsigned min,unsigned max)
{
    struct ustar h, expected={.mode="0000644",.uid="0000000",.gid="0000000",
        .mtime="00000000000",.type='0',.magic="ustar",.version={'0','0'}};
    if (ab_input_read(in,&h,sizeof(h))) return -1;
    uint64_t n=0;
    for (size_t i=0;i<sizeof(h.size)-1;i++) {
        if (h.size[i]<'0' || h.size[i]>'7') return -1;
        n=n*8+h.size[i]-'0';
    }
    if (n<min || n>max) return -1;
    unsigned size=n;
    char path[sizeof(expected.name)+1];
    int len=snprintf(path,sizeof(path),"%s%s%s",group,*group?"/":"",name);
    if (len<=0 || (size_t)len>sizeof(expected.name)) return -1;
    memcpy(expected.name,path,len);
    octal(expected.size,11,size);
    memset(expected.sum,' ',sizeof(expected.sum));
    unsigned checksum=0;
    for (size_t i=0;i<sizeof(expected);i++) checksum+=((unsigned char *)&expected)[i];
    octal(expected.sum,6,checksum);
    expected.sum[6]=0;
    if (memcmp(&h,&expected,sizeof(h))) return -1;

    int out=openat(dir,name,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (out<0) return -1;
    unsigned char buf[32768];
    unsigned left=size;
    while (left) {
        unsigned chunk=left<sizeof(buf)?left:sizeof(buf);
        if (ab_input_read(in,buf,chunk) || write(out,buf,chunk)!=(ssize_t)chunk) break;
        left-=chunk;
    }
    unsigned pad=(-size)%BLOCK;
    return close(out) || left || ab_input_read(in,buf,pad) || memcmp(buf,zeros,pad) ? -1 : 0;
}

struct piece {
    unsigned group;
    const struct ab_region *region;
};

static int bodies(struct ab_input *in,int root,const struct ab_release *r)
{
    static const char *const groups[]={"a","b","payload"};
    struct piece files[6+16];
    size_t count=0;
    for (unsigned s=0;s<2;s++)
        for (int j=14;j>=12;j--)
            files[count++]=(struct piece){s,&r->slots[s].regions[j]};
    for (unsigned j=0;j<16;j++)
        if (r->slots[0].regions[j].kind==AB_PAYLOAD)
            files[count++]=(struct piece){2,&r->slots[0].regions[j]};

    /* Check the full signed wire length and available tmpfs pages before
     * copying any images. Each shared payload occurs exactly once. */
    struct statvfs fs;
    if (fstatvfs(root,&fs) || !fs.f_frsize) return -1;
    uint64_t wire=sizeof(zeros),blocks=0;
    for (size_t i=0;i<count;i++) {
        uint64_t n=files[i].region->length;
        wire+=BLOCK+((n+BLOCK-1)/BLOCK)*BLOCK;
        blocks+=(n+fs.f_frsize-1)/fs.f_frsize;
    }
    if (!ab_input_fits(in,wire) || blocks>fs.f_bavail) return -1;

    size_t i=0;
    for (unsigned g=0;i<count;g++) {
        if (mkdirat(root,groups[g],0700)) return -1;
        int sub=openat(root,groups[g],O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
        if (sub<0) return -1;
        int rc=0;
        while (i<count && files[i].group==g && !rc) {
            const struct ab_region *part=files[i++].region;
            rc=member(in,sub,groups[g],part->name,part->length,part->length);
        }
        if (close(sub) || rc) return -1;
    }
    unsigned char end[sizeof(zeros)];
    return ab_input_read(in,end,sizeof(end)) || memcmp(end,zeros,sizeof(end)) ? -1 : 0;
}

static int unpack(struct ab_input *in,int root,const char *dir)
{
    struct ab_release r;
    return member(in,root,"","manifest.json",1,16384) || member(in,root,"","manifest.sig",1,256) ||
           ab_verify_manifest(dir,AB_KEY,&r) || r.version!=2 ||
           member(in,root,"","vendor_info",r.vendor_length,r.vendor_length) || bodies(in,root,&r) ? -1 : 0;
}

int ab_unpack_archive(const char *archive,char dir[AB_STAGE_PATH])
{
    int root=private_tmpfs();
    if (root<0) return -1;
    struct ab_input in;
    if (!ab_input_open(&in,archive)) {
        /* Terminal dot is the actual directory, not the procfs symlink.
         * Root stays pinned through full verification and cache import. */
        snprintf(dir,AB_STAGE_PATH,"/proc/self/fd/%d/.",root);
        if (!ab_input_finish(&in,!unpack(&in,root,dir))) return root;
    }
    close(root);
    return -1;
}
