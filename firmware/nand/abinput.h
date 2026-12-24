// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABINPUT_H
#define RG_ABINPUT_H
#include <stdint.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <zlib.h>

struct ab_channel {
    int fd,exitfd;
    pid_t pid;
    int64_t deadline;
};

struct ab_input {
    struct ab_channel channel;
    struct stat before;
    z_stream z;
    uint64_t received,consumed;
    int gzip,eof,ended,sourcefd;
    unsigned char buffer[32768];
};

/* Root-owned local file or one HTTP(S) response. The caller must finish
 * every successful open, passing success only after the exact tar trailer. */
int ab_input_open(struct ab_input *in,const char *source);
int ab_input_read(struct ab_input *in,void *buf,size_t len);
int ab_input_fits(const struct ab_input *in,uint64_t remaining);
int ab_input_finish(struct ab_input *in,int success);
#endif
