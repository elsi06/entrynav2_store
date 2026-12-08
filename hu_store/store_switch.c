/* BusyBox mv can follow a symlink to a directory. Switch slots with rename(2). */
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *next = "/opt/entry-store/.current-next";
    if (argc != 2 || (strcmp(argv[1], "A") && strcmp(argv[1], "B")))
        return 1;
    const char *target = !strcmp(argv[1], "A") ? "slots/A" : "slots/B";
    unlink(next);
    if (symlink(target, next) || rename(next, "/opt/entry-store/current")) {
        perror("switching store slot");
        return 1;
    }
    sync();
    return 0;
}
