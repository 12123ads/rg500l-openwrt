/* Only built into the private QEMU test initramfs. */
#define main physical_peer_pid1
#include "persistboot.c"
#undef main
#include <sys/reboot.h>
#include <sys/syscall.h>

/* The test module accepts only the QEMU virt machine and its token-bound
 * disposable disk. No host NAND or USB device is attached to this guest. */
static void seed_guest_nand(void)
{
    unsigned char page[PAGE];
    static const unsigned char final[] = {
        0, 'A', 'B', '0', 255, 255, 255, 255, 14, 0, 1, 0, 15, 6, 0, 0
    };
    int fd, input;
    ssize_t n;

    expect("/proc/device-tree/compatible", "linux,dummy-virt");
    CHECK(access("/sys/class/mtd/mtd0", F_OK) < 0 && errno == ENOENT);
    wait_path("/dev/vda");
    fd = open("/nandsim.ko", O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0 && !syscall(SYS_finit_module, fd, GUEST_NAND_OPTIONS, 0) && !close(fd));
    wait_path("/dev/mtd42");
    fd = open("/dev/mtd3", O_WRONLY);
    CHECK(fd >= 0);
    memset(page, 0xff, sizeof(page));
    memcpy(page + 2048, final, sizeof(final));
    for (int i = 0; i < 4; i++)
        CHECK(pwrite(fd, page, PAGE, (off_t)i * PEB) == PAGE);
    CHECK(!close(fd));
    input = open("/b38.ubi", O_RDONLY);
    fd = open("/dev/mtd42", O_WRONLY);
    CHECK(input >= 0 && fd >= 0);
    while ((n = read(input, page, sizeof(page))) > 0)
        CHECK(n == PAGE && write(fd, page, sizeof(page)) == PAGE);
    CHECK(n == 0 && !close(input) && !close(fd));
}

/* Observe from inside the new root. procd execs as PID 1 only after
 * /etc/preinit exits. The marker requires the real /proc/mounts, four
 * MTD reads, readonly ROM binds, whiteouts and writes to the RAM upper. */
static void observe_procd(void)
{
    char executable[128];
    pid_t child = fork();

    CHECK(child >= 0);
    if (child)
        return;
    CHECK(!chroot("/trial") && !chdir("/"));
    for (int i = 0; i < 1500; i++) {
        ssize_t n = readlink("/proc/1/exe", executable, sizeof(executable) - 1);

        if (n > 0) {
            executable[n] = 0;
            if (!strcmp(executable, "/sbin/procd")) {
                expect("/tmp/rg500l-med-peer", "final-pending");
                expect("/sys/class/ubi/ubi0/mtd_num", "42");
                puts("MED-PEER PASS final-pending on B38, PID 1 /sbin/procd");
                fflush(stdout);
                reboot(RB_POWER_OFF);
                _exit(1);
            }
        }
        usleep(20000);
    }
    puts("MED-PEER timed out waiting for B38 procd");
    fflush(stdout);
    reboot(RB_POWER_OFF);
    _exit(1);
}

int main(void)
{
    CHECK(getpid() == 1);
    log_fd = STDERR_FILENO;
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));
    seed_guest_nand();
    check_no_attach();
    check_control();
    int control = attach_ubi(SLOT_MTD, 20);
    CHECK(!close(control));
    wait_path("/dev/ubi0_1");
    check_ubi(SLOT_MTD);
    mount_root_volume();
    check_root_files();
    verify_peer_root();
    prepare_peer_view();
    check_ecc();
    observe_procd();
    /* Physical board and MED registration are outside this guest's scope. */
    handoff();
}
