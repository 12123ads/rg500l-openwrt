#pragma once
#include <stddef.h>
#include <sys/types.h>
#include "layout.h"

#if !defined(RG_SIMULATED) || (RG_SIMULATED != 0 && RG_SIMULATED != 1)
#error "A-only baseline unavailable"
#endif
#if defined(RG_MODEL_PROFILE) != defined(RG_MODEL_VERSION)
#error "Incomplete model policy"
#endif
#ifdef RG_MODEL_PROFILE
#if RG_MODEL_VERSION < 1 || RG_MODEL_VERSION > 2147483647
#error "Invalid model release"
#endif
#define RG_STR1(x) #x
#define RG_STR(x) RG_STR1(x)
#define RG_MODEL_ID "RG500L-v2:" RG_MODEL_PROFILE ":" RG_STR(RG_MODEL_VERSION)
#endif
void rg_device_fd(int fd, const char *path);

#define RG_DIR "/tmp/rg500l-full"
#define RG_IMAGE RG_DIR "/image.bin"
#define RG_BACKUP "/tmp/sysupgrade.tgz"
#define RG_KEYS "/etc/rg500l/release-keys"
#define RG_PUB RG_KEYS "/" RG_KEY_NAME
#define RG_LEB (RG_PEB - 2 * RG_PAGE)

struct rg_image {
    off_t boot_off, root_off, sig_off;
    size_t boot_len, root_len, sig_len;
    int root_lebs, data_lebs;
};

_Noreturn void rg_fail(const char *phase);
#define RG_CHECK(expr, phase) do { if (!(expr)) rg_fail(phase); } while (0)
void rg_hash(int fd, off_t offset, size_t length, size_t ff_padding, char digest[65]);
void rg_verify(int fd, size_t length, const char *unit, struct rg_image *image);
void rg_write(int fd, const struct rg_image *image, int old_root_lebs,
              int backup_fd, size_t backup_size, const char *backup_sha);
void rg_media(int *old_root, int *old_data, int *available);
