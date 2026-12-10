/* A separate process restores the original read-only root even if the installer exits early. */
#include "aa_write_window.h"
#include <errno.h>
#include <fcntl.h>
#include <mntent.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <unistd.h>

static int wait_success(pid_t pid) {
    int status;
    if (pid < 0) return 0;
    while (waitpid(pid, &status, 0) < 0)
        if (errno != EINTR) return 0;
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static int root_readonly(void) {
    struct statvfs fs;
    return statvfs("/", &fs) ? -1 : !!(fs.f_flag & ST_RDONLY);
}

static int supported_root(void) {
    FILE *mounts = setmntent("/proc/mounts", "r");
    if (!mounts) return 0;
    struct mntent *entry;
    int supported = 0;
    while ((entry = getmntent(mounts)))
        if (!strcmp(entry->mnt_dir, "/") && !strcmp(entry->mnt_type, "ext4") && hasmntopt(entry, "ro"))
            supported = 1;
    endmntent(mounts);
    struct stat root, dir;
    if (!supported || stat("/", &root) || access("/opt/hmi/bin/HmiMain3D", X_OK)) return 0;
    const char *parents[] = {"/opt", "/opt/hmi", "/opt/hmi/data", "/opt/hmi/data/ro",
                             "/opt/hmi/data/ro/Plugins"};
    for (size_t i = 0; i < sizeof(parents)/sizeof(parents[0]); ++i)
        if (lstat(parents[i], &dir) || !S_ISDIR(dir.st_mode) || dir.st_uid != 0 ||
            dir.st_dev != root.st_dev || (dir.st_mode & 0022)) return 0;
    return 1;
}

static int remount(int readonly) {
    pid_t child = fork();
    if (child == 0) {
        execl("/bin/busybox.nosuid", "busybox", "mount", "-o",
              readonly ? "remount,ro" : "remount,rw", "/", (char *)0);
        _exit(1);
    }
    return wait_success(child) && root_readonly() == readonly;
}

static int restore(void) {
    sync();
    if (root_readonly() == 1) return 1;
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (remount(1)) return 1;
        sleep(1);
    }
    fputs("EntryStore Android Auto: could not restore read-only root\n", stderr);
    return 0;
}

static ssize_t receive(int socket, char *byte) {
    ssize_t n;
    do n = read(socket, byte, 1); while (n < 0 && errno == EINTR);
    return n;
}

static void guard_write(int socket) {
    if (setsid() < 0) _exit(1);
    signal(SIGHUP, SIG_IGN);
    signal(SIGINT, SIG_IGN);
    signal(SIGTERM, SIG_IGN);
    signal(SIGPIPE, SIG_IGN);
    char byte;
    if (remount(0) && write(socket, "1", 1) == 1)
        receive(socket, &byte); /* EOF on commit, failure, or death of the installer. */
    _exit(restore() ? 0 : 1);
}

int aa_begin_write(struct aa_write_window *window) {
    /* The fixed Store OTA bootstrap already uses this lock around its own write window. */
    window->lock_fd = open("/run/entry-store-update.lock", O_CREAT | O_RDWR | O_NOFOLLOW, 0600);
    if (window->lock_fd < 0 || flock(window->lock_fd, LOCK_EX | LOCK_NB)) return 0;
    int readonly = root_readonly();
    if (readonly == 0) return 1;
    if (readonly < 0 || !supported_root()) return 0;
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return 0;
    window->guard = fork();
    if (window->guard == 0) {
        close(pair[0]);
        guard_write(pair[1]);
    }
    close(pair[1]);
    window->socket_fd = pair[0];
    char ready;
    return window->guard > 0 && receive(pair[0], &ready) == 1 && ready == '1';
}

int aa_end_write(struct aa_write_window *window, int result) {
    if (window->socket_fd >= 0) close(window->socket_fd);
    if (window->guard > 0 && !wait_success(window->guard)) {
        restore();
        result = 1;
    }
    if (window->lock_fd >= 0) close(window->lock_fd);
    return result;
}
