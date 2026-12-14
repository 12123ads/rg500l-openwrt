/* SPDX-License-Identifier: GPL-2.0+ */
#pragma once
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PAGE 4096
#define ERASE 262144
#define SIGLEN 3680
#define HEADER 20
#define PREFIX 256
#define MAX_BODY (PREFIX + HEADER + SIGLEN + (32 << 20))

bool matches(const char *path, const char *text);
bool safe_layout(void);
bool mount_root(void);
bool validate(const unsigned char *buf, size_t len);
bool flash_image(const unsigned char *buf, size_t len);
void serve(const char *ip, bool sim);
