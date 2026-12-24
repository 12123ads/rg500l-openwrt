// SPDX-License-Identifier: GPL-2.0-only
/* Diskless ARM64 guest. Real manager dispatch, ROM usign, HTTP/TLS client,
 * gzip decoder, receiver and cache. The board, system images and modem
 * answers are fixtures. No NAND backend or writable host device is linked. */
#define main device_manager
#include "abmanager.c"
#undef main
#include <arpa/inet.h>
#include <assert.h>
#include <net/if.h>
#include <poll.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/wait.h>

#define FOREIGN_DIR "/tmp/rg-ab/incoming"
#define HTTP "http://ota.test:18080/"
#define HTTPS "https://ota.test:18443/"
static struct ab_live live={.serial=10,.state="confirmed",.control="0f0001000e000100",
    .id="11111111-1234-4abc-8000-000000000001",.batch="cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd"};
int ab_live_read(struct ab_live *out)
{
    int fd=open("/tmp/test-live",O_RDONLY);
    if (fd<0) return -1;
    ssize_t n=read(fd,out,sizeof(*out));
    return close(fd) || n!=sizeof(*out) ? -1 : 0;
}
int ab_check_seed(const struct ab_live *l,const struct ab_release *r)
{
    return l->serial==r->serial && !strcmp(l->batch,r->batch) ? 0 : -1;
}

int ab_check_payloads(const struct ab_slot *r,const struct ab_payloads *f,unsigned s)
{
    char c;
    return r->regions[14].length==1 && pread(f->fd[s][14],&c,1,0)==1 && c=='a'+(int)s ? 0 : -1;
}

int ab_inner(const struct ab_release *r,const struct ab_payloads *f,unsigned s)
{
    char data[6];
    return r->version==2 && pread(f->fd[s][12],data,6,0)==6 &&
           !memcmp(data,s?"boot-b":"boot-a",6) ? 0 : -1;
}

int ab_plan(const struct ab_live *l,const struct ab_package *p,const struct ab_package *next,
            const char *purpose,int apply)
{
    assert(apply && l->serial==10 && p->r.serial==10 && !strcmp(purpose,"upgrade") &&
           next->r.serial==11 && l->control[8*l->active+5]=='1');
    int fd=open("/tmp/test-commits",O_CREAT|O_EXCL|O_WRONLY,0600);
    assert(fd>=0 && write(fd,"x",1)==1 && !close(fd));
    struct ab_release received;
    return ab_verify(next->source,AB_KEY,&received) || received.serial!=11 ||
           strcmp(received.endc,"ENDC_211028") || strcmp(received.manifest_sha256,next->r.manifest_sha256);
}
int ab_factory_control(const struct ab_live *l,const char *word) { (void)l; (void)word; abort(); }
int ab_services(const struct ab_live *l) { (void)l; abort(); }
int ab_download_ready(const struct ab_live *l) { return ab_services(l); }

static void absent(const char *name)
{
    struct stat st;
    assert(lstat(name,&st)<0 && errno==ENOENT);
}

static void put(const char *path,const char *value)
{
    int fd=open(path,O_CREAT|O_TRUNC|O_WRONLY|O_NOFOLLOW,0600);
    assert(fd>=0 && write(fd,value,strlen(value))==(ssize_t)strlen(value) && !close(fd));
}

static int query_fixture(int argc,char **argv)
{
    if (argc!=3 || strcmp(argv[0],"/usr/bin/mipc_wan_cli") ||
        strcmp(argv[1],"--at_cmd") || strcmp(argv[2],"AT+QKENDC") ||
        access("/archive-test-modem",F_OK)) return 1;
    int lock=open("/at.lock",O_RDONLY);
    assert(lock>=0 && flock(lock,LOCK_EX|LOCK_NB)<0 && errno==EWOULDBLOCK && !close(lock));
    int fd=open("/queries",O_WRONLY|O_APPEND|O_CREAT,0600);
    assert(fd>=0 && write(fd,"x",1)==1 && !close(fd));
    fd=open("/reply",O_RDONLY);
    char buf[1024];
    ssize_t n=read(fd,buf,sizeof(buf));
    assert(n>=0 && n<(ssize_t)sizeof(buf) && !close(fd) && write(1,buf,n)==n);
    return access("/fail",F_OK)==0;
}

static long bytes(const char *path)
{
    struct stat st;
    if (stat(path,&st)) { assert(errno==ENOENT); return 0; }
    return st.st_size;
}
#define queries() bytes("/modemroot/queries")
#define commits bytes("/tmp/test-commits")

static pid_t start_cli(const char *op,const char *path)
{
    int fd=open("/tmp/test-live",O_WRONLY|O_CREAT|O_TRUNC,0600);
    assert(fd>=0 && write(fd,&live,sizeof(live))==sizeof(live) && !close(fd));
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        if (!strcmp(op,"check-archive"))
            execl("/rom/usr/sbin/rg-ab","/rom/usr/sbin/rg-ab",op,path,(char *)NULL);
        else {
            /* procd validates with services alive immediately before stage2. */
            char *check[]={"/rom/usr/sbin/rg-ab","check-archive",(char *)path,NULL};
            if (device_manager(3,check)) _exit(1);
            execl("/rom/usr/sbin/rg-ab","/rom/usr/sbin/rg-ab",op,path,"reset",(char *)NULL);
        }
        _exit(127);
    }
    return pid;
}

static int run(const char *op,const char *path)
{
    pid_t pid=start_cli(op,path);
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status));
    return WEXITSTATUS(status);
}

static struct sockaddr_in endpoint(unsigned port)
{
    return (struct sockaddr_in){.sin_family=AF_INET,.sin_port=htons(port),
                                .sin_addr={.s_addr=htonl(INADDR_LOOPBACK)}};
}

static pid_t start_server(void)
{
    /* Only lo exists. No guest NIC or host port forwarding is configured. */
    int fd=socket(AF_INET,SOCK_DGRAM,0);
    struct ifreq request={.ifr_name="lo"};
    assert(fd>=0 && !ioctl(fd,SIOCGIFFLAGS,&request));
    request.ifr_flags|=IFF_UP;
    assert(!ioctl(fd,SIOCSIFFLAGS,&request) && !close(fd));
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        execl("/rom/usr/sbin/uhttpd","uhttpd","-f","-h","/www","-p","127.0.0.1:18080",
              "-s","127.0.0.1:18443","-C","/server.crt","-K","/server.key",(char *)NULL);
        _exit(127);
    }
    struct sockaddr_in addr=endpoint(18080);
    for (unsigned i=0;i<100;i++) {
        fd=socket(AF_INET,SOCK_STREAM,0);
        assert(fd>=0);
        int rc=connect(fd,(struct sockaddr *)&addr,sizeof(addr));
        close(fd);
        if (!rc) return pid;
        assert(waitpid(pid,NULL,WNOHANG)==0);
        usleep(20000);
    }
    abort();
}

static void interrupted_download(void)
{
    int listener=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
    struct sockaddr_in addr=endpoint(18081);
    assert(listener>=0 && !bind(listener,(struct sockaddr *)&addr,sizeof(addr)) && !listen(listener,1));
    pid_t pid=start_cli("check-archive","http://127.0.0.1:18081/stalled");
    struct pollfd socket_ready={.fd=listener,.events=POLLIN};
    assert(poll(&socket_ready,1,5000)==1);
    int conn=accept(listener,NULL,NULL);
    char request[2048]={0};
    size_t n=0;
    while (!strstr(request,"\r\n\r\n")) {
        ssize_t chunk=read(conn,request+n,sizeof(request)-1-n);
        assert(chunk>0);
        n+=chunk;
    }
    assert(strstr(request,"GET /stalled "));
    int source=open("/raw",O_RDONLY);
    struct stat st;
    char part[4096];
    assert(source>=0 && !fstat(source,&st) && read(source,part,sizeof(part))==sizeof(part));
    assert(dprintf(conn,"HTTP/1.1 200 OK\r\nContent-Length: %ld\r\n\r\n",(long)st.st_size)>0 &&
           write(conn,part,sizeof(part))==sizeof(part) && !close(source));
    assert(intake_lock()<0);
    int lock=slot_lock(WRITER,0);
    assert(lock>=0 && !close(lock));
    int status;
    assert(!kill(pid,SIGKILL) && waitpid(pid,&status,0)==pid &&
           WIFSIGNALED(status) && WTERMSIG(status)==SIGKILL);
    socket_ready.fd=conn;
    assert(poll(&socket_ready,1,3000)==1 && read(conn,part,1)==0);
    close(conn);
    close(listener);
    lock=intake_lock();
    assert(lock>=0 && !close(lock));
    absent(AB_STATE "/incoming");
    assert(!access(FOREIGN_DIR "/keep",F_OK));
}

static void prior(void)
{
    struct ab_release r;
    assert(!ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&r));
    struct ab_txn t={.serial=10,.phase="complete",.purpose="mirror",.source='b',.target='a'};
    strcpy(t.batch,r.batch);
    strcpy(t.manifest_sha256,r.manifest_sha256);
    strcpy(t.boot_id,live.id);
    strcpy(t.control,live.control);
    memset(t.config_sha256,'a',64);
    assert(!ab_txn_write(AB_STATE,&t));
}

int main(int argc,char **argv)
{
    if (getpid()!=1) {
        if (!strcmp(argv[0],"/rom/usr/sbin/rg-ab")) return device_manager(argc,argv);
        return query_fixture(argc,argv);
    }
    assert(!mount("proc","/proc","proc",0,NULL) && !mount("sysfs","/sys","sysfs",0,NULL));
    char model[32]={0};
    int fd=open("/proc/device-tree/model",O_RDONLY);
    assert(fd>=0 && read(fd,model,sizeof(model))==sizeof("linux,dummy-virt") &&
           !strcmp(model,"linux,dummy-virt") && !close(fd));
    struct timespec now={.tv_sec=TEST_EPOCH};
    assert(!clock_settime(CLOCK_REALTIME,&now));
    umask(077);
    assert(!mount("tmpfs","/tmp","tmpfs",0,"size=16m") &&
           !mount("/overlay","/overlay",NULL,MS_BIND,NULL));
    assert(!mkdir("/tmp/rg500l",0700) && !mkdir("/tmp/rg-ab",0700) && !mkdir(FOREIGN_DIR,0700));
    put(FOREIGN_DIR "/keep","");
    put(AB_LOCK,"");
    put("/modemroot/archive-test-modem","");
    put("/tmp/rg500l/at.lock","");
    put("/modemroot/at.lock","");
    assert(!mount("/tmp/rg500l/at.lock","/modemroot/at.lock",NULL,MS_BIND,NULL));
    const char *matching="+QKENDC: ENDC_211028\r\nOK\r\n";
    put("/modemroot/reply",matching);
    assert(!mount(NULL,"/",NULL,MS_REMOUNT|MS_NOATIME,NULL) &&
           !mount(NULL,"/overlay",NULL,MS_REMOUNT|MS_BIND|MS_RELATIME,NULL));
    assert(!readonly_preflight());
    assert(!mount(NULL,"/overlay",NULL,MS_REMOUNT|MS_BIND|MS_RDONLY,NULL) && readonly_preflight());
    pid_t server=start_server();
    interrupted_download();

    assert(!mount(NULL,"/tmp",NULL,MS_REMOUNT,"size=24k"));
    assert(run("check-archive","/ota") && !queries());
    assert(!mount(NULL,"/tmp",NULL,MS_REMOUNT,"size=16m"));
    absent(AB_STATE "/transaction.json");
    /* Image validation is allowed before the current slot succeeds and
     * with read-only state. No planner or configuration export can run. */
    strcpy(live.state,"pending");
    live.control[5]='0';
    const char *good[]={"/raw","/ota",HTTP "ota",HTTPS "ota","container:/container"};
    const long verified=sizeof(good)/sizeof(*good);
    for (size_t i=0;i<sizeof(good)/sizeof(*good);i++) {
        put("/modemroot/reply",i==1?"ENDC_211028\r\nOK\r\n":matching);
        assert(!run("check-archive",good[i]) && queries()==(long)i+1 && !commits);
    }
    absent(AB_STATE "/incoming");
    const char *ca="/rom/etc/ssl/certs/ca-certificates.crt";
    assert(!rename(ca,"/saved-ca") && run("check-archive",HTTPS "ota") && !rename("/saved-ca",ca));
    const char *remote_bad[]={HTTP "missing",HTTPS "changed","https://wrong.test:18443/ota",
                              "file:///ota","http://ota.test/\r\nheader"};
    for (size_t i=0;i<sizeof(remote_bad)/sizeof(*remote_bad);i++)
        assert(run("check-archive",remote_bad[i]));
    for (unsigned i=0;;i++) {
        char bad[32];
        snprintf(bad,sizeof(bad),"/bad%u",i);
        if (access(bad,F_OK)) break;
        assert(run("check-archive",bad));
    }
    assert(queries()==verified && !commits);
    absent("/escaped");
    assert(!symlink("/ota","/tmp/link") && run("check-archive","/tmp/link"));
    assert(!mkfifo("/tmp/fifo",0600) && run("check-archive","/tmp/fifo"));
    assert(!link("/ota","/hard") && run("check-archive","/ota") && !unlink("/hard"));
    assert(!chmod("/ota",0666) && run("check-archive","/ota") && !chmod("/ota",0600));
    assert(run("check-archive",FOREIGN_DIR) && queries()==verified);
    live.serial=9;
    assert(run("check-archive","/ota") && queries()==verified);
    live.serial=10;

    assert(!mount(NULL,"/overlay",NULL,MS_REMOUNT|MS_BIND|MS_NOATIME,NULL) && readonly_preflight());
    prior();
    assert(run("apply-archive",HTTP "ota") && !commits && queries()==verified+1);
    live.control[5]='1';
    strcpy(live.state,"confirmed");
    /* A past -T never authorizes another file, another HTTP response, or
     * the same image after the running modem reports a different ENDC. */
    assert(!rename("/ota","/original") && !rename("/changed","/ota"));
    assert(run("apply-archive","/ota") && !commits && queries()==verified+1);
    assert(!rename("/ota","/changed") && !rename("/original","/ota"));
    const char *invalid[]={"+QKENDC: ENDC_999999\r\nOK\r\n","AT+QKENDC\r\nOK\r\n",
                           "+QKENDC: ENDC_211028\r\n+QKENDC: ENDC_211028\r\n",
                           "+QKENDC: ENDC_211028\r\nERROR\r\n"};
    for (unsigned i=0;i<sizeof(invalid)/sizeof(*invalid);i++) {
        put("/modemroot/reply",invalid[i]);
        assert(run("check-archive","/ota") && run("apply-archive",HTTP "ota") && !commits);
    }
    put("/modemroot/reply",matching);
    put("/modemroot/fail","");
    assert(run("apply-archive",HTTPS "ota") && !commits && !unlink("/modemroot/fail"));
    absent(AB_STATE "/incoming");
    assert(!run("apply-archive",HTTPS "ota") && commits==1);
    absent(AB_STATE "/incoming");
    assert(!access(FOREIGN_DIR "/keep",F_OK));
    assert(!kill(server,SIGTERM) && waitpid(server,NULL,0)==server);
    puts("AB archive guest PASS");
    fflush(stdout);
    return reboot(RB_POWER_OFF);
}
