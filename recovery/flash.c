// SPDX-License-Identifier: GPL-2.0+
#include "rescue.h"
#include <mtd/mtd-user.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <sys/mount.h>

#define ROOT "/dev/mtd29"
#define SIGN "/dev/mtd28"

static bool run(char *const argv[])
{
	pid_t pid = fork();
	if (!pid) {
		execv(argv[0], argv);
		perror(argv[0]);
		_exit(127);
	}
	int status;
	return pid > 0 && waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static bool save(const char *name, const unsigned char *data, size_t n)
{
	int fd = open(name, O_CREAT | O_TRUNC | O_WRONLY | O_NOFOLLOW, 0600);
	if (fd < 0)
		return false;
	bool ok = write(fd, data, n) == (ssize_t)n;
	return !close(fd) && ok;
}

static bool partition(int idx, const char *name, unsigned offset, unsigned size)
{
	char path[96], val[40];
	snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/name", idx);
	if (!matches(path, name))
		return false;
	snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/offset", idx);
	snprintf(val, sizeof(val), "%u", offset);
	if (!matches(path, val))
		return false;
	snprintf(path, sizeof(path), "/dev/mtd%d", idx);
	int fd = open(path, O_RDONLY);
	if (fd < 0)
		return false;
	struct mtd_info_user info;
	bool ok = !ioctl(fd, MEMGETINFO, &info) && info.type == MTD_NANDFLASH &&
		info.size == size && info.writesize == PAGE && info.erasesize == ERASE;
	close(fd);
	return ok;
}

bool safe_layout(void)
{
	FILE *f = fopen("/proc/cmdline", "r");
	char s[4096];
	if (!f)
		return false;
	bool ok = fgets(s, sizeof(s), f) && strchr(s, '\n');
	fclose(f);
	if (!ok)
		return false;
	int slots = 0, roots = 0;
	for (char *p = strtok(s, " \t\n"); p; p = strtok(NULL, " \t\n")) {
		if (!strncmp(p, "bootslot=", 9)) {
			if (strcmp(p, "bootslot=a"))
				return false;
			slots++;
		}
		if (!strncmp(p, "ubi.mtd=", 8)) {
			if (strcmp(p, "ubi.mtd=29"))
				return false;
			roots++;
		}
	}
	return slots == 1 && roots == 1 &&
		partition(27, "boot_a", 0x11500000, 32 << 20) &&
		partition(28, "rootfs_sig_a", 0x13500000, 1 << 20) &&
		partition(29, "rootfs_a", 0x13600000, 256 << 20) &&
		partition(41, "rootfs_sig_b", 0x2bb00000, 1 << 20) &&
		partition(42, "rootfs_b", 0x2bc00000, 256 << 20);
}

/* usign authenticates all bytes except its own fixed, zero-padded envelope. */
bool validate(const unsigned char *buf, size_t len)
{
	if (len < PREFIX + HEADER + SIGLEN + 3 * ERASE || len > MAX_BODY)
		return false;
	const unsigned char *body = buf + PREFIX;
	const unsigned char *root = body + HEADER + SIGLEN;
	size_t bytes = len - (root - buf);
	uint32_t claimed;
	memcpy(&claimed, body + 16, 4);
	if (memcmp(body, "RG500L-EU/AB256", 16) || claimed != bytes || bytes % ERASE ||
	    memcmp(body + HEADER, "\x88\x16\x88\x58", 4) || memcmp(root, "UBI#", 4))
		return false;
	size_t n = strnlen((char *)buf, PREFIX);
	if (!n || n == PREFIX)
		return false;
	for (size_t i = n; i < PREFIX; i++)
		if (buf[i])
			return false;
	bool ok = save("/tmp/sig", buf, n) && save("/tmp/msg", body, len - PREFIX) &&
		run((char *[]){"/usign", "-V", "-p", "/public", "-m", "/tmp/msg", "-x", "/tmp/sig", NULL});
	unlink("/tmp/msg");
	unlink("/tmp/sig");
	return ok;
}

/* initramfs is the only mounted root. Never detach a different slot. */
static bool detach(void)
{
	if (matches("/sys/class/ubi/ubi0/mtd_num", "29")) {
		if (!access("/dev/ubiblock0_0", F_OK) &&
		    !run((char *[]){"/ubiblock", "-r", "/dev/ubi0_0", NULL}))
			return false;
		if (!run((char *[]){"/ubidetach", "/dev/ubi_ctrl", "-m", "29", NULL}))
			return false;
	}
	for (int i = 0; i < 32; i++) {
		char p[80];
		snprintf(p, sizeof(p), "/sys/class/ubi/ubi%d/mtd_num", i);
		if (matches(p, "29") || matches(p, "28"))
			return false;
	}
	return true;
}

bool mount_root(void)
{
	if (!matches("/sys/class/ubi/ubi0/mtd_num", "29") ||
	    !matches("/sys/class/ubi/ubi0_0/name", "rootfs"))
		return false;
	if (access("/dev/ubiblock0_0", F_OK) &&
	    !run((char *[]){"/ubiblock", "-c", "/dev/ubi0_0", NULL}))
		return false;
	if (mount("/dev/ubiblock0_0", "/rom", "squashfs", MS_RDONLY, NULL))
		return false;
	char banner[128] = {0};
	int fd = open("/rom/etc/openwrt_release", O_RDONLY);
	bool ok = fd >= 0 && read(fd, banner, sizeof(banner) - 1) > 0 &&
		strstr(banner, "DISTRIB_RELEASE='23.05.3'") &&
		!access("/rom/etc/preinit", X_OK) && !access("/rom/sbin/init", X_OK);
	if (fd >= 0)
		close(fd);
	if (!ok)
		umount("/rom");
	return ok;
}

static uint32_t ec_crc(const uint8_t *p)
{
	uint32_t crc = 0xffffffff;
	for (int i = 0; i < 60; ++i) {
		crc ^= p[i];
		for (int j = 0; j < 8; ++j)
			crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0);
	}
	return __builtin_bswap32(crc);
}

static bool readback(const unsigned char *root, size_t len)
{
	static uint8_t data[ERASE];
	int fd = open(ROOT, O_RDONLY);
	if (fd < 0)
		return false;
	for (int64_t off = 0; len && off < (256 << 20); off += ERASE) {
		int bad = ioctl(fd, MEMGETBADBLOCK, &off);
		if (bad > 0)
			continue;
		if (bad || pread(fd, data, ERASE, off) != ERASE)
			break;
		/* ubiformat changes erase counters, image sequence and EC CRC. */
		uint32_t crc = ec_crc(data);
		if (memcmp(data, root, 8) || memcmp(data+16, root+16, 8) ||
		    memcmp(data+60, &crc, 4) || memcmp(data+64, root+64, ERASE-64))
			break;
		root += ERASE;
		len -= ERASE;
	}
	close(fd);
	return !len;
}

bool flash_image(const unsigned char *buf, size_t len)
{
	if (!safe_layout() || !validate(buf, len))
		return false;
	const uint8_t *sig = buf + PREFIX + HEADER;
	const uint8_t *root = sig + SIGLEN;
	size_t bytes = len - (root - buf);
	int fd = open(SIGN, O_RDWR | O_SYNC | O_CLOEXEC);
	if (fd < 0)
		return false;
	bool ok = false;
	/* LK expects the signature at the start. Fail before erasing for any bad signature block. */
	for (int64_t off = 0; off < (1 << 20); off += ERASE)
		if (ioctl(fd, MEMGETBADBLOCK, &off))
			goto end;
	if (!save("/tmp/root", root, bytes) || !detach() ||
	    !run((char *[]){"/ubiformat", ROOT, "-y", "-q", "-s", "4096", "-O", "4096", "-f", "/tmp/root", NULL}) ||
	    !readback(root, bytes))
		goto end;
	if (!run((char *[]){"/ubiattach", "/dev/ubi_ctrl", "-m", "29", "-d", "0", "-O", "4096", NULL}) ||
	    !mount_root() || umount("/rom"))
		goto end;
	puts("RG500L: rootfs_a verified; mounted OpenWrt 23.05.3; writing rootfs_sig_a");
	uint8_t page[PAGE], check[PAGE];
	memset(page, 0xff, PAGE);
	memcpy(page, sig, SIGLEN);
	for (uint32_t off = 0; off < (1 << 20); off += ERASE) {
		struct erase_info_user block = {off, ERASE};
		if (ioctl(fd, MEMERASE, &block))
			goto end;
	}
	ok = pwrite(fd, page, PAGE, 0) == PAGE && pread(fd, check, PAGE, 0) == PAGE &&
		!memcmp(page, check, PAGE);
end:
	unlink("/tmp/root");
	close(fd);
	sync();
	return ok;
}
