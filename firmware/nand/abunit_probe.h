// SPDX-License-Identifier: GPL-2.0-only
/* Bind the physical board to the signed same-unit reference. */
#include "abunit.h"
#include <mbedtls/sha256.h>

static void digest(const void *data,size_t size,char out[65])
{
    unsigned char sum[32];
    CHECK(!mbedtls_sha256(data,size,sum,0));
    for (unsigned i=0;i<32;i++)
        snprintf(out+2*i,3,"%02x",sum[i]);
}

static void unit(void)
{
    uint32_t words[200];
    char chip[33],sha[65];
    int fd=open("/sys/bus/nvmem/devices/mtk-devinfo0/nvmem",O_RDONLY|SAFE);
    if (fd<0 && errno==ENOENT) {
        /* The 6.18 board gets the same logical words from LK. */
        uint32_t count;
        fd=open(DT "chosen/atag,devinfo",O_RDONLY|SAFE);
        CHECK(fd>=0 && read(fd,&count,4)==4 && count==200);
    }
    CHECK(fd>=0 && read(fd,words,sizeof(words))==sizeof(words) &&
          read(fd,chip,1)==0 && !close(fd));
    for (int i=0;i<4;i++)
        snprintf(chip+8*i,9,"%08x",words[12+i]);
    digest(chip,32,sha);
    CHECK(!strcmp(sha,AB_UNIT_SHA256));
}
