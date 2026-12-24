// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "abinput.h"
#include "abruntime.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <linux/openat2.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum { LIMIT=704*1024*1024 };
#define ROM_LOADER "/rom/lib/ld-musl-aarch64.so.1"
#define FETCH "/rom/bin/uclient-fetch"
#define CA "/rom/etc/ssl/certs/ca-certificates.crt"
#define MODEM_CLI "/usr/bin/mipc_wan_cli"

static int64_t milliseconds(void)
{
    struct timespec t;
    return clock_gettime(CLOCK_MONOTONIC,&t) ? -1 : (int64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}

static int ready(int fd,int64_t deadline)
{
    struct pollfd p={.fd=fd,.events=POLLIN};
    for (;;) {
        int64_t now=milliseconds();
        if (now<0 || now>=deadline) return 0;
        int n=poll(&p,1,deadline-now);
        if (n<0 && errno==EINTR) continue;
        return n==1 && (p.revents&(POLLIN|POLLHUP));
    }
}

static int finish_channel(struct ab_channel *c,int success)
{
    int closed=close(c->fd);
    if (c->pid>0) {
        if (!success || !ready(c->exitfd,c->deadline)) {
            if (c->exitfd>=0) syscall(SYS_pidfd_send_signal,c->exitfd,SIGKILL,NULL,0);
            else kill(c->pid,SIGKILL);
            success=0;
        }
        int status;
        pid_t got;
        do {
            got=waitpid(c->pid,&status,0);
        } while (got<0 && errno==EINTR);
        success=success && got==c->pid && WIFEXITED(status) && WEXITSTATUS(status)==0;
        if (c->exitfd>=0) close(c->exitfd);
    }
    return success && !closed ? 0 : -1;
}

/* The downloader and the AT client receive fixed argv vectors. Bound the
 * entire child lifetime, including a blocked AT flock or a stalled server.
 * A killed manager must not leave either child running. */
static int command(struct ab_channel *c,const char *program,char *const args[],
                   int at_lock,unsigned seconds)
{
    int pipefd[2];
    int64_t now=milliseconds();
    if (now<0 || pipe2(pipefd,O_CLOEXEC)) return -1;
    pid_t parent=getpid(),child=fork();
    if (!child) {
        if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent) _exit(126);
        if (at_lock>=0 && flock(at_lock,LOCK_EX)) _exit(126);
        close(pipefd[0]);
        if (dup2(pipefd[1],STDOUT_FILENO)<0 || fcntl(STDOUT_FILENO,F_SETFD,0)) _exit(126);
        int null=open("/dev/null",O_RDWR|O_CLOEXEC);
        if (null<0 || dup2(null,STDIN_FILENO)<0 || dup2(null,STDERR_FILENO)<0 ||
            fcntl(STDIN_FILENO,F_SETFD,0) || fcntl(STDERR_FILENO,F_SETFD,0)) _exit(126);
        char *const env[]={"PATH=/usr/bin:/bin","LC_ALL=C",NULL};
        if (at_lock>=0) {
            /* Reuse the same lock as radio/netifd. The parent keeps this
             * open description locked across exec, timeout and waitpid. */
            int exe=open(program,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
            if (exe<0 || chroot("/modemroot") || chdir("/")) _exit(126);
            fexecve(exe,args,env);
        } else {
            execve(program,args,env);
        }
        _exit(127);
    }
    close(pipefd[1]);
    if (child<0) {
        close(pipefd[0]);
        return -1;
    }
    c->pid=child;
    c->fd=pipefd[0];
    c->deadline=now+(int64_t)seconds*1000;
    c->exitfd=syscall(SYS_pidfd_open,child,0);
    if (c->exitfd<0) return finish_channel(c,0);
    return 0;
}

static ssize_t receive(const struct ab_channel *c,void *data,size_t len)
{
    for (;;) {
        if (c->pid>0 && !ready(c->fd,c->deadline)) return -1;
        ssize_t n=read(c->fd,data,len);
        if (n>=0 || errno!=EINTR) return n;
    }
}

static int fetch(struct ab_channel *c,const char *url,size_t scheme)
{
    const char *host=url+scheme;
    if (!*host || *host=='/' || *host=='?' || *host=='#') return -1;
    for (const unsigned char *p=(const unsigned char *)host;*p;p++)
        if (*p<=0x20 || *p==0x7f) return -1;
    char *const args[]={ROM_LOADER,"--library-path","/rom/lib:/rom/usr/lib",FETCH,
        "--no-proxy","--ca-certificate=" CA,"-q","-T","30","-O","-","--",(char *)url,NULL};
    return command(c,ROM_LOADER,args,-1,3600);
}

static int file_source(const char *path,struct stat *st)
{
    /* Pin a regular file before opening it. In particular, never open a
     * device driver or FIFO in order to discover its type. */
    struct open_how how={.flags=O_PATH|O_CLOEXEC,.resolve=RESOLVE_NO_SYMLINKS};
    if (strstr(path,"://")) return -1;
    int pin=syscall(SYS_openat2,AT_FDCWD,path,&how,sizeof(how));
    if (pin<0) return -1;
    int fd=-1;
    if (!fstat(pin,st) && S_ISREG(st->st_mode) && st->st_uid==geteuid() &&
        !(st->st_mode&0022) && st->st_nlink==1 && st->st_size>0 && st->st_size<=LIMIT+65536) {
        char name[48];
        snprintf(name,sizeof(name),"/proc/self/fd/%d",pin);
        fd=open(name,O_RDONLY|O_CLOEXEC|O_NOATIME);
    }
    close(pin);
    return fd;
}

static ssize_t wire(struct ab_input *in,void *buf,size_t n)
{
    if (in->eof) return 0;
    ssize_t got=receive(&in->channel,buf,n);
    if (got<0 || (size_t)got>LIMIT-in->received) return -1;
    in->received+=got;
    in->eof=!got;
    return got;
}

int ab_input_open(struct ab_input *in,const char *path)
{
    if (!path || !*path || *path=='-') return -1;
    memset(in,0,sizeof(*in));
    in->sourcefd=-1;
    size_t scheme=0;
    if (!strncmp(path,"http://",7)) scheme=7;
    else if (!strncmp(path,"https://",8)) scheme=8;
    if (!strncmp(path,"container:",10)) {
        in->sourcefd=file_source(path+10,&in->before);
        if (in->sourcefd<0) return -1;
        char descriptor[48];
        snprintf(descriptor,sizeof(descriptor),"/proc/self/fd/%d",in->sourcefd);
        char *const args[]={ROM_LOADER,"--library-path","/rom/lib:/rom/usr/lib",
            "/rom/bin/busybox","tar","-xOf",descriptor,
            "sysupgrade-quectel_rg500l-eu/ab256.ota",NULL};
        int rc=fcntl(in->sourcefd,F_SETFD,0) ||
               command(&in->channel,ROM_LOADER,args,-1,3600);
        if (fcntl(in->sourcefd,F_SETFD,FD_CLOEXEC) || rc) {
            close(in->sourcefd);
            if (!rc) finish_channel(&in->channel,0);
            return -1;
        }
    } else if (scheme) {
        if (fetch(&in->channel,path,scheme)) return -1;
    } else {
        in->channel.fd=file_source(path,&in->before);
        if (in->channel.fd<0) return -1;
    }
    size_t n=0;
    while (n<2) {
        ssize_t got=wire(in,in->buffer+n,2-n);
        if (got<=0) {
            if (in->sourcefd>=0) close(in->sourcefd);
            return finish_channel(&in->channel,0);
        }
        n+=got;
    }
    in->gzip=in->buffer[0]==0x1f && in->buffer[1]==0x8b;
    if (in->gzip && inflateInit2(&in->z,MAX_WBITS+16)!=Z_OK) {
        if (in->sourcefd>=0) close(in->sourcefd);
        return finish_channel(&in->channel,0);
    }
    in->z.next_in=in->buffer;
    in->z.avail_in=n;
    return 0;
}

static ssize_t next(struct ab_input *in,unsigned char *buf,unsigned len)
{
    z_stream *z=&in->z;
    if (!in->gzip) {
        if (!z->avail_in) return wire(in,buf,len);
        unsigned n=z->avail_in<len?z->avail_in:len;
        memcpy(buf,z->next_in,n);
        z->next_in+=n;
        z->avail_in-=n;
        return n;
    }
    if (in->ended) return 0;
    z->next_out=buf;
    z->avail_out=len;
    for (;;) {
        if (!z->avail_in && !in->eof) {
            ssize_t n=wire(in,in->buffer,sizeof(in->buffer));
            if (n<0) return -1;
            z->next_in=in->buffer;
            z->avail_in=n;
        }
        unsigned before=z->avail_in;
        int rc=inflate(z,Z_NO_FLUSH);
        if (rc==Z_STREAM_END) in->ended=1;
        else if (rc!=Z_OK || (before==z->avail_in && len==z->avail_out)) return -1;
        if (in->ended || z->avail_out<len) return len-z->avail_out;
    }
}

int ab_input_read(struct ab_input *in,void *buf,size_t len)
{
    if (len>LIMIT-in->consumed) return -1;
    unsigned char *p=buf;
    while (len) {
        ssize_t n=next(in,p,len);
        if (n<=0) return -1;
        p+=n;
        len-=n;
        in->consumed+=n;
    }
    return 0;
}

int ab_input_fits(const struct ab_input *in,uint64_t remaining)
{
    return remaining<=LIMIT-in->consumed && (in->gzip || in->channel.pid ||
           in->consumed+remaining==(uint64_t)in->before.st_size);
}

int ab_input_finish(struct ab_input *in,int success)
{
    unsigned char extra;
    int ok=success && next(in,&extra,1)==0;
    if (in->gzip) {
        /* Require the gzip CRC/ISIZE and transport EOF. Concatenated gzip
         * members and unsigned trailing bytes are outside the release. */
        ok=ok && in->ended && !in->z.avail_in && !wire(in,&extra,1);
        if (inflateEnd(&in->z)!=Z_OK) ok=0;
    }
    if (ok && (!in->channel.pid || in->sourcefd>=0)) {
        const struct stat *s=&in->before;
        struct stat t;
        ok=!fstat(in->sourcefd>=0?in->sourcefd:in->channel.fd,&t) && t.st_size==s->st_size &&
           t.st_ctim.tv_sec==s->st_ctim.tv_sec && t.st_ctim.tv_nsec==s->st_ctim.tv_nsec &&
           t.st_mtim.tv_sec==s->st_mtim.tv_sec && t.st_mtim.tv_nsec==s->st_mtim.tv_nsec;
    }
    if (in->sourcefd>=0 && close(in->sourcefd)) ok=0;
    return finish_channel(&in->channel,ok);
}

static int at_matches(char *text,const char *expected)
{
    int found=0;
    char *rest=text,*line;
    while ((line=strsep(&rest,"\r\n"))) {
        line+=strspn(line," \t");
        size_t len=strlen(line);
        while (len && (line[len-1]==' ' || line[len-1]=='\t')) line[--len]=0;
        if (!strcmp(line,"ERROR") || !strncmp(line,"+CME ERROR:",11) ||
            !strncmp(line,"+CMS ERROR:",11)) return 0;
        /* The factory comparison also accepts a bare ENDC token. Ignore
         * the echoed AT command and never take a value from diagnostic text. */
        const char *key=*line=='+' ? line+1 : line;
        const char *value=line;
        if (!strncmp(key,"QKENDC",6)) {
            const char *colon=key+6;
            colon+=strspn(colon," \t");
            if (*colon!=':') return 0;
            value=colon+1;
            value+=strspn(value," \t");
        } else if (strncmp(line,"ENDC_",5)) {
            continue;
        }
        if (found || strcmp(value,expected)) return 0;
        found=1;
    }
    return found;
}

int ab_check_endc(const char *expected)
{
    if (!expected || !*expected) return -1;
    int dir=open("/tmp/rg500l",O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
    if (dir<0) return -1;
    struct stat st;
    struct statfs fs;
    int lock=-1;
    if (!fstatfs(dir,&fs) && fs.f_type==TMPFS_MAGIC &&
        !fstat(dir,&st) && st.st_uid==geteuid() && !(st.st_mode&0022))
        lock=openat(dir,"at.lock",O_CREAT|O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
    close(dir);
    if (lock<0) return -1;
    int rc=-1;
    char *const args[]={MODEM_CLI,"--at_cmd","AT+QKENDC",NULL};
    struct ab_channel c;
    if (!fstat(lock,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
        st.st_nlink==1 && !(st.st_mode&0022) &&
        !command(&c,"/rom/opt/rg500l/vendor" MODEM_CLI,args,lock,10)) {
        char reply[4097];
        size_t used=0;
        while (used<sizeof(reply)) {
            ssize_t n=receive(&c,reply+used,sizeof(reply)-used);
            if (!n) {
                reply[used]=0;
                rc=!memchr(reply,0,used) && at_matches(reply,expected) ? 0 : -1;
                break;
            }
            if (n<0) break;
            used+=n;
        }
        rc=finish_channel(&c,!rc);
    }
    close(lock);
    return rc;
}
