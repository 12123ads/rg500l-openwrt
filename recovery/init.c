// SPDX-License-Identifier: GPL-2.0+
#include "rescue.h"
#include <arpa/inet.h>
#include <linux/input.h>
#include <net/if.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>

bool matches(const char *path, const char *text)
{
	char s[256] = {0};
	int fd = open(path, O_RDONLY);
	if (fd < 0)
		return false;
	ssize_t n = read(fd, s, sizeof(s) - 1);
	close(fd);
	s[strcspn(s, "\n")] = 0;
	return n > 0 && !strcmp(s, text);
}

/* Do not trust the event number. Query the current (already pressed) state. */
static bool pressed(void)
{
	for (int i = 0; i < 16; ++i) {
		char path[64], name[64] = {0};
		uint8_t keys[KEY_MAX/8 + 1] = {0};
		snprintf(path, sizeof(path), "/dev/input/event%d", i);
		int fd = open(path, O_RDONLY | O_NONBLOCK);
		if (fd < 0)
			continue;
		bool held = ioctl(fd, EVIOCGNAME(sizeof(name)), name) > 0 &&
			!strcmp(name, "gpio-keys") &&
			ioctl(fd, EVIOCGKEY(sizeof(keys)), keys) >= 0 && (keys[0] & 0x40);
		close(fd);
		if (held)
			return true;
	}
	return false;
}

static void normal_boot(void)
{
	if (!mount_root())
		return;
	/* Restore the mount environment expected by OpenWrt preinit. */
	puts("RG500L: starting OpenWrt");
	umount2("/proc", MNT_DETACH);
	umount2("/sys", MNT_DETACH);
	umount2("/dev", MNT_DETACH);
	if (!chdir("/rom") && !mount(".", "/", NULL, MS_MOVE, NULL) &&
	    !chroot(".") && !chdir("/"))
		execl("/etc/preinit", "/etc/preinit", NULL);
	perror("preinit");
	reboot(RB_AUTOBOOT);
	for (;;)
		pause();
}

static bool network(const char *iface, const char *ip)
{
	struct ifreq req = {0};
	struct sockaddr_in *addr = (void *)&req.ifr_addr;
	int fd = socket(AF_INET, SOCK_DGRAM, 0);
	if (fd < 0)
		return false;
	snprintf(req.ifr_name, sizeof(req.ifr_name), "%s", iface);
	addr->sin_family = AF_INET;
	addr->sin_addr.s_addr = inet_addr(ip);
	bool ok = !ioctl(fd, SIOCSIFADDR, &req);
	addr->sin_addr.s_addr = inet_addr("255.255.255.0");
	ok = ok && !ioctl(fd, SIOCSIFNETMASK, &req) && !ioctl(fd, SIOCGIFFLAGS, &req);
	req.ifr_flags |= IFF_UP;
	ok = ok && !ioctl(fd, SIOCSIFFLAGS, &req);
	close(fd);
	return ok;
}

int main(void)
{
	if (getpid() != 1)
		return 1;
	setbuf(stdout, NULL);
	puts("RG500L: RAM rescue init");
	if (mount("proc", "/proc", "proc", 0, NULL) ||
	    mount("sysfs", "/sys", "sysfs", 0, NULL) ||
	    mount("devtmpfs", "/dev", "devtmpfs", 0, NULL))
		goto fail;
	bool sim = matches("/proc/device-tree/compatible", "linux,dummy-virt");
	if (!sim && !matches("/proc/device-tree/compatible", "mediatek,evb6890v1_64_cpe"))
		goto fail;
	int held = 0;
	if (!sim) {
		for (int i = 0; i < 30 && held < 15; i++) {
			held = pressed() ? held + 1 : 0;
			usleep(100000);
		}
	}
	/* The simulated NAND starts empty and exercises this same fallback. */
	if (held < 15)
		normal_boot();
	puts("RG500L: entering web recovery");
	const char *ip = sim ? "10.0.2.15" : "192.168.1.1";
	const char *port = sim ? "eth0" : "eth1";
	while (!network(port, ip))
		sleep(1);
	signal(SIGPIPE, SIG_IGN);
	serve(ip, sim);
fail:
	perror("RG500L rescue stopped");
	for (;;)
		pause();
}
