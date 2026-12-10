/* Emulator regression fixture. Interrupt a worker while its root write window is open. */
#include "aa_write_window.h"
#include <signal.h>
#include <sys/statvfs.h>

int main(void) {
    struct aa_write_window window = {-1, -1, -1};
    struct statvfs fs;
    if (!aa_begin_write(&window) || statvfs("/", &fs) || (fs.f_flag & ST_RDONLY))
        return aa_end_write(&window, 1);
    raise(SIGKILL);
    return aa_end_write(&window, 1);
}
