// SPDX-License-Identifier: GPL-2.0-only
// Test-only guest interposer. Leave the real files, inode numbers and locks in place.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static int held_fd = -1;
static unsigned int attempts;
static FILE *failed_read;

static int armed(void)
{
	const char *marker = getenv("TEST_CONFIG_ACTIVE");
	return marker && access(marker, F_OK) == 0;
}

static int fault(const char *name)
{
	const char *mode = getenv("TEST_CONFIG_FAULT");
	return mode && !strcmp(mode, name) && armed();
}

static int target(const char *name)
{
	const char *path = getenv("TEST_CONFIG_PATH");
	return path && !strcmp(path, name);
}

static int target_fd(int fd)
{
	char link[64], path[4096];
	snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
	ssize_t n = readlink(link, path, sizeof(path) - 1);
	if (n < 0 || (size_t)n >= sizeof(path) - 1) return 0;
	path[n] = 0;
	return target(path);
}

int flock(int fd, int operation)
{
	static int (*next)(int, int);
	if (!next) next = dlsym(RTLD_NEXT, "flock");
	if (operation != LOCK_EX || !armed() || !target_fd(fd))
		return next(fd, operation);

	attempts++;
	if (fault("reopen")) {
		struct stat st;
		if (fstat(fd, &st) != 0) _exit(81);
		int pipe = open(getenv("TEST_CONFIG_READY"), O_WRONLY | O_CLOEXEC);
		if (pipe < 0 || dprintf(pipe, "%" PRIuMAX "\n", (uintmax_t)st.st_ino) < 0) _exit(82);
		close(pipe);
		if (attempts == 1) {
			char byte;
			pipe = open(getenv("TEST_CONFIG_GO"), O_RDONLY | O_CLOEXEC);
			if (pipe < 0 || read(pipe, &byte, 1) != 1) _exit(83);
			close(pipe);
		}
	} else if (attempts > 1) {
		// A permanent access failure must return to the caller on its first attempt.
		_exit(84);
	}
	int rc = next(fd, operation);
	if (!rc) held_fd = fd;
	return rc;
}

char *realpath(const char *path, char *resolved)
{
	static char *(*next)(const char *, char *);
	if (!next) next = dlsym(RTLD_NEXT, "realpath");
	if (held_fd >= 0 && target(path) && fault("realpath")) { errno = EIO; return NULL; }
	return next(path, resolved);
}

int stat(const char *path, struct stat *buf)
{
	static int (*next)(const char *, struct stat *);
	if (!next) next = dlsym(RTLD_NEXT, "stat");
	if (held_fd >= 0) {
		char link[64];
		snprintf(link, sizeof(link), "/proc/self/fd/%d", held_fd);
		if ((target(path) && fault("target_stat")) || (!strcmp(path, link) && fault("fd_stat"))) {
			errno = EIO;
			return -1;
		}
	}
	return next(path, buf);
}

int lstat(const char *path, struct stat *buf)
{
	static int (*next)(const char *, struct stat *);
	if (!next) next = dlsym(RTLD_NEXT, "lstat");
	if (target(path) && fault("lookup")) { errno = EACCES; return -1; }
	return next(path, buf);
}

size_t fread(void *p, size_t size, size_t count, FILE *stream)
{
	static size_t (*next)(void *, size_t, size_t, FILE *);
	if (!next) next = dlsym(RTLD_NEXT, "fread");
	if (held_fd >= 0 && fileno(stream) == held_fd) {
		if (fault("read")) { failed_read = stream; errno = EIO; return 0; }
		if (count > 1 && fault("short")) return next(p, size, count - 1, stream);
	}
	return next(p, size, count, stream);
}

int ferror(FILE *stream)
{
	static int (*next)(FILE *);
	if (!next) next = dlsym(RTLD_NEXT, "ferror");
	if (stream == failed_read) { failed_read = NULL; return 1; }
	return next(stream);
}
