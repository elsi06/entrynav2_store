#ifndef AA_WRITE_WINDOW_H
#define AA_WRITE_WINDOW_H
#include <sys/types.h>

struct aa_write_window {
    int lock_fd;
    int socket_fd;
    pid_t guard;
};
int aa_begin_write(struct aa_write_window *window);
int aa_end_write(struct aa_write_window *window, int result);
#endif
