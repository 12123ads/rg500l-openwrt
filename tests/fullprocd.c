/*
 * Host harness for firmware/full/procd-failure.patch.
 *
 * The real patched upgraded.c is linked with this file.  fork, execvp,
 * chroot, getpid and reboot are redirected with -Wl,--wrap=... so the test
 * can drive every handoff outcome without changing the source under test.
 * watchdog_init() stands in for the procd watchdog and keeps a uloop timer
 * running: a failure that leaves PID 1 in uloop keeps ticking, while a
 * failure that falls through to reboot() exits through the wrapper first.
 *
 * No host process is rebooted and no real /lib/upgrade/stage2 is executed.
 */
#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <libubox/uloop.h>

int rg_upgraded_main(int argc, char **argv);
void watchdog_init(int preinit);
pid_t __real_fork(void);
pid_t __wrap_fork(void);
pid_t __wrap_getpid(void);
int __wrap_chroot(const char *path);
int __wrap_reboot(int cmd);
int __wrap_execvp(const char *file, char *const argv[]);

static struct uloop_timeout watchdog_timer;
static int watchdog_ticks;
static int watchdog_limit;

static long elapsed_ms(void)
{
	struct timespec now;

	if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
		return -1;
	return now.tv_sec * 1000L + now.tv_nsec / 1000000L;
}

static void watchdog_cb(struct uloop_timeout *timeout)
{
	watchdog_ticks++;
	printf("WATCHDOG %d %ld\n", watchdog_ticks, elapsed_ms());
	fflush(stdout);

	if (watchdog_ticks >= watchdog_limit) {
		printf("WATCHDOG DONE\n");
		fflush(stdout);
		_exit(0);
	}
	uloop_timeout_set(timeout, 100);
}

void watchdog_init(int preinit)
{
	const char *limit = getenv("RG_TEST_TICKS");

	(void)preinit;
	watchdog_limit = limit ? atoi(limit) : 5;
	if (watchdog_limit < 1)
		watchdog_limit = 1;

	watchdog_timer.cb = watchdog_cb;
	uloop_timeout_set(&watchdog_timer, 100);
}

pid_t __wrap_getpid(void)
{
	/* upgraded.c refuses to run unless it is PID 1. */
	return 1;
}

int __wrap_chroot(const char *path)
{
	(void)path;
	return 0;
}

int __wrap_reboot(int cmd)
{
	printf("REBOOT %d %ld\n", cmd, elapsed_ms());
	fflush(stdout);
	_exit(77);
}

int __wrap_execvp(const char *file, char *const argv[])
{
	const char *scenario = getenv("RG_TEST_SCENARIO");

	(void)file;
	(void)argv;

	if (scenario && !strcmp(scenario, "exec-fail")) {
		errno = EACCES;
		return -1;
	}
	if (scenario && !strcmp(scenario, "fail"))
		_exit(42);
	if (scenario && !strcmp(scenario, "signal"))
		raise(SIGKILL);

	/* "ok" and "lost": a successful exec is followed by a clean exit. */
	_exit(0);
}

pid_t __wrap_fork(void)
{
	const char *scenario = getenv("RG_TEST_SCENARIO");
	pid_t pid;

	if (scenario && !strcmp(scenario, "fork-fail")) {
		errno = EAGAIN;
		return -1;
	}

	pid = __real_fork();
	if (pid > 0 && scenario && !strcmp(scenario, "lost")) {
		/* Reap the child before uloop can see it: the result is lost. */
		kill(pid, SIGKILL);
		while (waitpid(pid, NULL, 0) < 0 && errno == EINTR)
			;
	}
	return pid;
}

int main(void)
{
	char *argv[] = { "rg-upgraded", "/tmp/rg500l-full/image.bin",
			 "/lib/upgrade/do_stage2", NULL };
	const char *scenario = getenv("RG_TEST_SCENARIO");
	int rc;

	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("SCENARIO %s\n", scenario ? scenario : "ok");
	fflush(stdout);

	rc = rg_upgraded_main(3, argv);

	/* PID 1 must never get here: success reboots, failure stays in uloop. */
	printf("UNEXPECTED RETURN %d\n", rc);
	fflush(stdout);
	return 5;
}
