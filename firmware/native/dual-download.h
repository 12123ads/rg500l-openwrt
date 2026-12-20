/* SPDX-License-Identifier: GPL-2.0-only */
/* Compiled only into the clean AB candidate. The slow NAND checks must
 * not block PID 1 or its watchdog. No path or argument comes from ubus. */
#include <sys/wait.h>
#include <time.h>
#define RG_RESERVATION "/tmp/rg500l-download-started"
#define RG_CHECKER "/rom/lib/rg500l/download-check"

static struct uloop_process download_child;
static struct ubus_request_data download_request;
static struct ubus_context *download_context;
static int download_pending;
static bool download_committed;
static struct timespec download_start;

static bool rg_in_time(void)
{
	struct timespec now;

	if (clock_gettime(CLOCK_BOOTTIME, &now))
		return false;
	return now.tv_sec < download_start.tv_sec + 90 ||
		(now.tv_sec == download_start.tv_sec + 90 && now.tv_nsec < download_start.tv_nsec);
}

static bool rg_equal(const char *name, const char *value, size_t length)
{
	char bytes[80];
	int fd = open(name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
	ssize_t n;

	if (fd < 0)
		return false;
	n = read(fd, bytes, sizeof(bytes));
	return !close(fd) && n == (ssize_t)length && !memcmp(bytes, value, length);
}

static bool rg_slot_profile(void)
{
	const char *action = "/proc/device-tree/chosen/rg500l,action";
	const char *model = "/rom/etc/rg500l/model";
	const char *root = "/sys/class/ubi/ubi0/mtd_num";

	if (rg_equal(model, "cellular\ngeneric\n7\n", 19))
		return rg_equal(RG_NAND "resident", "", 0) &&
			rg_equal(action, "resident", sizeof("resident")) &&
			rg_absent(RG_NAND "ab-a") && rg_absent(RG_NAND "ab-b");
	if (!rg_equal(model, "cellular\ngeneric\n8\n", 19) || !rg_absent(RG_NAND "resident"))
		return false;
	/* The read-only reservation helper also verifies the unique bootslot,
	 * release identity, signed root, fallback and all four misc records. */
	return (rg_equal(action, "ab-a", sizeof("ab-a")) && rg_equal(root, "29\n", 3) &&
		rg_equal(RG_NAND "ab-a", "", 0) && rg_absent(RG_NAND "ab-b")) ||
		(rg_equal(action, "ab-b", sizeof("ab-b")) && rg_equal(root, "42\n", 3) &&
		rg_equal(RG_NAND "ab-b", "", 0) && rg_absent(RG_NAND "ab-a"));
}

static bool rg_dual_profile(void)
{
	return !is_container() && rg_download_ready() &&
		rg_slot_profile() && rg_absent(RG_NAND "aonly") && rg_absent(RG_NAND "ab-rollback") &&
		rg_absent(RG_NAND "ubi-test") && rg_absent(RG_NAND "scratch-test") &&
		rg_equal("/tmp/rg500l-resident-state", "confirmed\n", 10) &&
		rg_absent("/rom/sbin/rgfull") && rg_absent("/sbin/rgfull") &&
		rg_absent("/tmp/rg500l-upgrade") && rg_absent("/tmp/rg500l-full") &&
		rg_absent("/tmp/sysupgrade") && rg_absent("/tmp/sysupgrade.tgz") &&
		rg_absent("/tmp/rg500l-visit-started") && rg_absent("/tmp/rg500l-returnb-started");
}

static void rg_result(struct uloop_process *process, int status)
{
	struct stat st;
	bool accepted = download_pending && process == &download_child &&
		WIFEXITED(status) && WEXITSTATUS(status) == 0 && rg_in_time() && rg_dual_profile() &&
		!lstat(RG_RESERVATION, &st) && S_ISREG(st.st_mode) && st.st_uid == 0 &&
		st.st_nlink == 1 && (st.st_mode & 07777) == 0600 && st.st_size == 0;

	if (!download_pending || process != &download_child)
		return;
	download_pending = 0;
	download_committed = accepted;
	ubus_complete_deferred_request(download_context, &download_request,
				       accepted ? 0 : UBUS_STATUS_NOT_SUPPORTED);
	if (accepted)
		procd_shutdown(RG_DOWNLOAD_EVENT);
}

static int system_reboot_download(struct ubus_context *ctx, struct ubus_object *obj,
				  struct ubus_request_data *req, const char *method,
				  struct blob_attr *msg)
{
	int status;
	pid_t pid;

	if (msg && blob_len(msg))
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (download_pending || download_committed || !rg_dual_profile() || !rg_absent(RG_RESERVATION))
		return UBUS_STATUS_NOT_SUPPORTED;
	if (clock_gettime(CLOCK_BOOTTIME, &download_start))
		return UBUS_STATUS_UNKNOWN_ERROR;
	pid = fork();
	if (pid < 0)
		return UBUS_STATUS_UNKNOWN_ERROR;
	if (!pid) {
		signal(SIGALRM, SIG_DFL);
		alarm(90);
		execl("/rom/bin/busybox", "sh", RG_CHECKER, (char *)NULL);
		_exit(127);
	}
	download_child.pid = pid;
	download_child.cb = rg_result;
	if (uloop_process_add(&download_child)) {
		kill(pid, SIGKILL);
		waitpid(pid, &status, 0);
		return UBUS_STATUS_UNKNOWN_ERROR;
	}
	ubus_defer_request(ctx, req, &download_request);
	download_context = ctx;
	download_pending = 1;
	return 0;
}
