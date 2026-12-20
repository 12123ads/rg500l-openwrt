// SPDX-License-Identifier: GPL-2.0-only
/* Built only for the tokenized virtual NAND. The normal S99 service calls
 * reconcile. The independent rc.local observer waits for its return code. */
#define main guest_main
#include "guest-manager.c"
#undef main

int main(int argc,char **argv)
{
    if (argc!=2 || strcmp(argv[1],"reconcile"))
        return guest_main(argc,argv);
    int console=open("/dev/console",O_WRONLY|O_CLOEXEC|O_NOFOLLOW);
    if (console<0 || getppid()!=1 || dprintf(console,"ABFACTORY S99 BEGIN\n")<0) return 1;
    int rc=guest_main(argc,argv);
    if (dprintf(console,"ABFACTORY S99 END %d\n",rc)<0 || close(console)) return 1;
    int fd=open("/tmp/abfactory-s99",O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);
    if (fd<0 || dprintf(fd,"%d\n",rc)<0 || close(fd)) return 1;
    return rc;
}
