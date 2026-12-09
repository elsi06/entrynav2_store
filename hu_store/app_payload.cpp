#include <cstdio>
#include <cstdlib>
#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
struct Blob {
    const char *name;
    const unsigned char *data;
    size_t size;
    mode_t mode;
};
#include "app_payload.inc"

bool trustedDirectory() {
    struct stat info;
    return !lstat(destination, &info) && S_ISDIR(info.st_mode) && info.st_uid == geteuid() &&
           (info.st_mode & 0777) == 0700;
}
bool writeBlob(const char *path, const Blob &blob) {
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, blob.mode);
    if (fd < 0)
        return false;
    size_t written = 0;
    while (written < blob.size) {
        ssize_t n = write(fd, blob.data + written, blob.size - written);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            break;
        written += n;
    }
    return close(fd) == 0 && written == blob.size;
}
} // namespace
const char *appToolDirectory() {
    if (trustedDirectory())
        return destination;
    char scratch[] = "/run/.entry-store-helpers.XXXXXX";
    if (!mkdtemp(scratch))
        return nullptr;
    bool ok = true;
    char path[256];
    for (const Blob &blob : blobs) {
        snprintf(path, sizeof(path), "%s/%s", scratch, blob.name);
        if (!writeBlob(path, blob)) {
            ok = false;
            break;
        }
    }
    if (ok && !rename(scratch, destination))
        return destination;
    for (const Blob &blob : blobs) {
        snprintf(path, sizeof(path), "%s/%s", scratch, blob.name);
        unlink(path);
    }
    rmdir(scratch);
    return trustedDirectory() ? destination : nullptr;
}
