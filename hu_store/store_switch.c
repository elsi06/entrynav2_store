/* BusyBox mv can follow a symlink to a directory. Switch slots with rename(2). */
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *root = "/opt/entry-store";
    const char *vehicle = "/var/local/data/entry-store/updater";
    const char *bridge = "/var/local/data/entry-store/updater/current";
    char active[128] = {0}, next[160], current[160];
    ssize_t n = readlink("/opt/entry-store/current", active, sizeof(active) - 1);
    if (n < 0) return 1;
    const char *target;
    if (argc == 2 && !strcmp(argv[1], "enable-vehicle")) {
        if (strcmp(active, "slots/A") && strcmp(active, bridge)) return 1;
        target = bridge;
    } else {
        if (argc != 2 || (strcmp(argv[1], "A") && strcmp(argv[1], "B")))
            return 1;
        target = !strcmp(argv[1], "A") ? "slots/A" : "slots/B";
        if (!strcmp(active, bridge)) root = vehicle;
    }
    snprintf(next, sizeof(next), "%s/.current-next", root);
    snprintf(current, sizeof(current), "%s/current", root);
    unlink(next);
    if (symlink(target, next) || rename(next, current)) {
        perror("switching store slot");
        return 1;
    }
    sync();
    return 0;
}
