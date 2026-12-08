/* Read the publisher's bounded USTAR format into a private staging directory.
   No archive path, link, mode, owner or timestamp is applied to the host. */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_TAR (16U * 1024 * 1024)
#define HMI "opt/hmi/data/ro/Plugins/EntryAad/"
struct file_rule {
    const char *name, *output;
    unsigned mode, limit;
};
static const struct file_rule files[] = {
    {"UPDATE", "UPDATE", 0644, 8192},
    {"UPDATE.sig", "UPDATE.sig", 0644, 4096},
    {"opt/aa/aa-supervisor", "slot/bin/aa-supervisor", 0755, MAX_TAR},
    {"opt/aa/entry-aad", "slot/bin/entry-aad", 0755, MAX_TAR},
    {HMI "libEntryAad.so", "slot/plugin/libEntryAad.so", 0755, MAX_TAR},
    {HMI "EntryAad.manifest", "slot/plugin/EntryAad.manifest", 0644, MAX_TAR},
    {HMI "EntryAad.xml", "slot/plugin/EntryAad.xml", 0644, MAX_TAR},
    {HMI "EntryAad_ALL_Images.zip", "slot/plugin/EntryAad_ALL_Images.zip", 0644, MAX_TAR},
    {HMI "EntryAad_ALL_Texts.zip", "slot/plugin/EntryAad_ALL_Texts.zip", 0644, MAX_TAR},
    {"INSTALLATION.md", NULL, 0644, MAX_TAR},
    {"LICENSE.md", NULL, 0644, MAX_TAR},
    {"MD5SUMS", NULL, 0644, 8192}};
#define NFILES (sizeof(files) / sizeof(*files))
/* UPDATE, its signature and all seven installed files are mandatory. */
#define REQUIRED_MASK ((1U << 9) - 1)
static const char *dirs[] = {"",
                             "opt",
                             "opt/aa",
                             "opt/hmi",
                             "opt/hmi/data",
                             "opt/hmi/data/ro",
                             "opt/hmi/data/ro/Plugins",
                             "opt/hmi/data/ro/Plugins/EntryAad"};
static int all_zero(const unsigned char *s, size_t n) {
    while (n--)
        if (*s++)
            return 0;
    return 1;
}
static int octal(const unsigned char *s, size_t n, unsigned *result) {
    unsigned v = 0;
    size_t i = 0;
    while (i < n && s[i] == ' ')
        ++i;
    size_t first = i;
    while (i < n && s[i] >= '0' && s[i] <= '7') {
        if (v > 0x1fffffffU)
            return 0;
        v = 8 * v + (s[i++] - '0');
    }
    if (i == first)
        return 0;
    while (i < n)
        if (s[i++] != 0 && s[i - 1] != ' ')
            return 0;
    *result = v;
    return 1;
}
static int regular_fd(const char *path, struct stat *st) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    if (fstat(fd, st) || !S_ISREG(st->st_mode) || st->st_size < 1024 || st->st_size > MAX_TAR ||
        st->st_size % 512) {
        close(fd);
        return -1;
    }
    return fd;
}
static int snapshot(const char *path) {
    struct stat st;
    int in = regular_fd(path, &st);
    if (in < 0)
        return 0;
    int out = open("archive", O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (out < 0) {
        close(in);
        return 0;
    }
    unsigned char buf[16384];
    ssize_t n;
    size_t size = 0;
    while ((n = read(in, buf, sizeof(buf))) > 0) {
        size += (size_t)n;
        if (size > (size_t)st.st_size || write(out, buf, n) != n)
            break;
    }
    int ok = n == 0 && size == (size_t)st.st_size;
    close(in);
    return close(out) == 0 && ok;
}
static int save(const struct file_rule *f, const unsigned char *p, size_t size) {
    if (!f->output)
        return 1;
    int fd = open(f->output, O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0)
        return 0;
    int ok = write(fd, p, size) == (ssize_t)size && !fchmod(fd, f->mode);
    return close(fd) == 0 && ok;
}
static int header_path(const unsigned char *h, char *dst, size_t cap) {
    size_t a = strnlen((const char *)h, 100), b = strnlen((const char *)h + 345, 155);
    if (!a || (a < 100 && !all_zero(h + a, 100 - a)) ||
        (b < 155 && !all_zero(h + 345 + b, 155 - b)))
        return 0;
    return snprintf(dst, cap, "%.*s%s%.*s", (int)b, h + 345, b ? "/" : "", (int)a, h) < (int)cap;
}
static int unpack(const char *version) {
    char base[128];
    if (snprintf(base, sizeof(base), "entrynav2-android-auto-%s/", version) >= (int)sizeof(base))
        return 0;
    struct stat st;
    int fd = regular_fd("archive", &st);
    if (fd < 0)
        return 0;
    size_t size = (size_t)st.st_size, pos = 0;
    unsigned char *bytes = malloc(size);
    if (!bytes) {
        close(fd);
        return 0;
    }
    while (pos < size) {
        ssize_t n = read(fd, bytes + pos, size - pos);
        if (n <= 0)
            break;
        pos += (size_t)n;
    }
    close(fd);
    if (pos != size || mkdir("slot", 0700) || mkdir("slot/bin", 0700) ||
        mkdir("slot/plugin", 0700)) {
        free(bytes);
        return 0;
    }
    FILE *records = fopen("records", "wx");
    if (!records) {
        free(bytes);
        return 0;
    }
    unsigned seen = 0, dir_seen = 0;
    int ok = 0;
    for (pos = 0; size - pos >= 512;) {
        const unsigned char *h = bytes + pos;
        if (all_zero(h, 512)) {
            ok = size - pos >= 1024 && all_zero(h, size - pos) &&
                 (seen & REQUIRED_MASK) == REQUIRED_MASK;
            break;
        }
        unsigned mode, length, cs, sum = 0;
        for (size_t i = 0; i < 512; i++)
            sum += (i >= 148 && i < 156) ? 32 : h[i];
        if (memcmp(h + 257,
                   "ustar\0"
                   "00",
                   8) ||
            !all_zero(h + 157, 100) || !octal(h + 148, 8, &cs) || cs != sum ||
            !octal(h + 124, 12, &length) || !octal(h + 100, 8, &mode) || length > size - pos - 512)
            break;
        char path[300];
        if (!header_path(h, path, sizeof(path)) || strncmp(path, base, strlen(base)))
            break;
        char *name = path + strlen(base);
        pos += 512;
        if (h[156] == '5') {
            if (length || mode != 0755)
                break;
            size_t n = strlen(name);
            if (n && name[n - 1] == '/')
                name[n - 1] = 0;
            size_t i = 0;
            while (i < sizeof(dirs) / sizeof(*dirs) && strcmp(name, dirs[i]))
                i++;
            if (i == sizeof(dirs) / sizeof(*dirs) || (dir_seen & (1U << i)))
                break;
            dir_seen |= 1U << i;
            continue;
        }
        if (h[156] != '0' && h[156] != 0)
            break;
        size_t i = 0;
        while (i < NFILES && strcmp(name, files[i].name))
            i++;
        if (i == NFILES || (seen & (1U << i)) || files[i].mode != mode || !length ||
            length > files[i].limit || !save(files + i, bytes + pos, length))
            break;
        seen |= 1U << i;
        if (i >= 2 && files[i].output &&
            fprintf(records, "%o %u %s %s\n", mode, length, name, files[i].output) < 0)
            break;
        pos += (length + 511U) & ~511U;
    }
    free(bytes);
    return fclose(records) == 0 && ok;
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "snapshot"))
        return !snapshot(argv[2]);
    if (argc == 3 && !strcmp(argv[1], "unpack"))
        return !unpack(argv[2]);
    return 1;
}
