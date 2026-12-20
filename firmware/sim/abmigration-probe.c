// SPDX-License-Identifier: GPL-2.0-only
/* These includes resolve to the frozen serial 9 sources in the private build
 * directory. Use the same complete offline verifier and isolate two read-only
 * predicates to distinguish manifest grammar from signed boot policy. */
#include "abinner.c"
#define main verify_package
#include "abverify.c"
#undef main
#include <fcntl.h>
#include <sys/mman.h>

static int check_tree(const char *path, const char *slot)
{
    if (strcmp(slot, "a") && strcmp(slot, "b"))
        return 2;
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) ||
        st.st_size < (off_t)sizeof(struct fdt_header) || st.st_size > 1 << 20)
        return 2;
    size_t length = st.st_size;
    void *dt = mmap(NULL, length, PROT_READ, MAP_PRIVATE, fd, 0);
    if (dt == MAP_FAILED || close(fd) || fdt_check_full(dt, length) ||
        fdt_node_check_compatible(dt, 0, "cyber,rg500l-eu-aa"))
        return 2;
    int nand = fdt_path_offset(dt, "/nfi@11005000/nand@0");
    int rc = nand < 0 ? 2 : !partitions_ok(dt, nand, slot[0] == 'b');
    return munmap(dt, length) ? 2 : rc;
}

int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "metadata")) {
        struct ab_release release;
        return !!ab_verify_manifest(argv[2], "/rom/etc/rg500l/maintenance.pub", &release);
    }
    if (argc == 4 && !strcmp(argv[1], "partitions"))
        return check_tree(argv[2], argv[3]);
    return verify_package(argc, argv);
}
