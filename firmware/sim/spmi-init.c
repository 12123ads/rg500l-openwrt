// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <unistd.h>
#ifndef RG_FIXTURE
#define RG_FIXTURE "/spmi.ko"
#endif
int main(void)
{
    if (getpid() != 1) return 1;
    int fd = open(RG_FIXTURE, O_RDONLY | O_NOFOLLOW);
    if (fd < 0 || syscall(SYS_finit_module, fd, "", 0)) perror(RG_FIXTURE);
    reboot(RB_POWER_OFF);
    return 1;
}
