/* Common lifecycle for locally verified app payloads. Only current changes at activation.
   The slot it replaces stays behind the previous link for one manual rollback. */
#ifdef STORE_AA_WRITE_WINDOW
#include "aa_write_window.h"
#endif
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

#ifndef STORE_FS_ROOT
#define STORE_FS_ROOT ""
#endif
#define BASE STORE_FS_ROOT "/opt/entry-store-apps"
#define DATA STORE_FS_ROOT "/var/local/data/entry-store-apps"
#define MAX_FILES 256
#define SLOT_BYTES (64U * 1024 * 1024)
/* Free space left on the slot filesystem after staging, for HMI logs and caches. */
#define RESERVE_BYTES (16ULL * 1024 * 1024)
#define SHARE_DIRS 3
#define AA STORE_FS_ROOT "/opt/entry-store-aa"
#define AA_SOURCE "Jiraiya43/EntryNav2-Android-Auto"
#ifndef AA_NATIVE_SOURCE
#define AA_NATIVE_SOURCE AA_SOURCE
#endif
#define PLUGINS STORE_FS_ROOT "/opt/hmi/data/ro/Plugins/"
#define LOCK STORE_FS_ROOT "/run/entry-store-install.lock"
typedef char Path[PATH_MAX];
enum { FAIL = 1, NOT_NEWER = 2, FOREIGN = 3, NO_PREVIOUS = 4 };
static const char *id, *source;
static int aa;
static Path root, active, previous, owner, plugin, bin, data;

static void join(Path out, const char *a, const char *b) {
    if (snprintf(out, PATH_MAX, "%s/%s", a, b) >= PATH_MAX)
        exit(FAIL);
}
static int part(const char *s, size_t n) {
    if (!n || n > 100 || !isalnum((unsigned char)s[0]))
        return 0;
    for (size_t i = 1; i < n; i++)
        if (!isalnum((unsigned char)s[i]) && !strchr("-._", s[i]))
            return 0;
    return 1;
}
static int number(const char *s, size_t n) {
    if (!n)
        return 0;
    for (size_t i = 0; i < n; i++)
        if (s[i] < '0' || s[i] > '9')
            return 0;
    return 1;
}
static int valid_version(const char *s) {
    if (!*s || strlen(s) > 80)
        return 0;
    for (int i = 0; i < 3; i++) {
        size_t n = strspn(s, "0123456789");
        if (!n || (n > 1 && *s == '0'))
            return 0;
        s += n;
        if (i < 2 && *s++ != '.')
            return 0;
    }
    for (int group = 0; group < 2; group++) {
        if (*s != (group ? '+' : '-'))
            continue;
        do {
            const char *p = ++s;
            while (isalnum((unsigned char)*s) || *s == '-')
                s++;
            size_t n = s - p;
            if (!n || (!group && n > 1 && *p == '0' && number(p, n)))
                return 0;
        } while (*s == '.');
    }
    return !*s;
}
static int token_cmp(const char *a, size_t n, const char *b, size_t m) {
    int an = number(a, n), bn = number(b, m);
    if (an != bn)
        return an ? -1 : 1;
    if (an && n != m)
        return n > m ? 1 : -1;
    int c = memcmp(a, b, n < m ? n : m);
    return c ? c : n > m ? 1 : n < m ? -1 : 0;
}
static int compare(const char *a, const char *b) {
    for (int i = 0; i < 3; i++) {
        size_t n = strspn(a, "0123456789"), m = strspn(b, "0123456789");
        int c = token_cmp(a, n, b, m);
        if (c)
            return c;
        a += n + (i < 2);
        b += m + (i < 2);
    }
    if (*a != '-' || *b != '-')
        return (*b == '-') - (*a == '-');
    do {
        ++a;
        ++b;
        size_t n = strcspn(a, ".+"), m = strcspn(b, ".+");
        int c = token_cmp(a, n, b, m);
        if (c)
            return c;
        a += n;
        b += m;
    } while (*a == '.' && *b == '.');
    return (*a == '.') - (*b == '.');
}
static int directory(const char *p) {
    struct stat st;
    return !lstat(p, &st) && S_ISDIR(st.st_mode);
}
static int absent(const char *p) {
    struct stat st;
    return lstat(p, &st) < 0 && errno == ENOENT;
}
static int make_dir(const char *p, mode_t mode) {
    return mkdir(p, mode) == 0 || (errno == EEXIST && directory(p));
}
static int linkto(const char *p, const char *value) {
    Path b;
    ssize_t n = readlink(p, b, sizeof(b) - 1);
    if (n < 0)
        return 0;
    b[n] = 0;
    return !strcmp(b, value);
}
static int compatible(const char *path, const char *group) {
    Path target;
    join(target, active, group);
    return absent(path) || linkto(path, target);
}
static int expose(const char *path, const char *group) {
    Path target;
    join(target, active, group);
    return linkto(path, target) || !symlink(target, path);
}
static int remove_link(const char *p) { return !unlink(p) || errno == ENOENT; }
static int remove_tree(const char *p) {
    struct stat st;
    if (lstat(p, &st))
        return errno == ENOENT;
    if (!S_ISDIR(st.st_mode))
        return !unlink(p);
    DIR *d = opendir(p);
    if (!d)
        return 0;
    struct dirent *e;
    int ok = 1;
    while (ok && (e = readdir(d))) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, ".."))
            continue;
        Path child;
        join(child, p, e->d_name);
        ok = remove_tree(child);
    }
    closedir(d);
    return ok && !rmdir(p);
}
static int owned(void) {
    int fd = open(owner, O_NOFOLLOW | O_RDONLY);
    if (fd < 0)
        return 0;
    char buf[256];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n < 1 || n >= (ssize_t)sizeof(buf) - 1)
        return 0;
    buf[n] = 0;
    return !strcasecmp(buf, source);
}
static int write_owner(const char *parent) {
    Path tmp, dest;
    join(tmp, parent, ".owner-next");
    join(dest, parent, "owner");
    if (!remove_link(tmp))
        return 0;
    int fd = open(tmp, O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0)
        return 0;
    size_t n = strlen(source);
    int ok = write(fd, source, n) == (ssize_t)n && !fsync(fd);
    return !close(fd) && ok && !rename(tmp, dest);
}
static int create_root(void) {
    if (!aa && !make_dir(BASE, 0755))
        return 0;
    Path temp;
    if (snprintf(temp, sizeof(temp), "%s.new.XXXXXX", root) >= (int)sizeof(temp) || !mkdtemp(temp))
        return 0;
    if (!chmod(temp, 0755) && write_owner(temp) && !rename(temp, root))
        return 1;
    remove_tree(temp);
    return 0;
}
static int read_active(char *version) {
    ssize_t n = readlink(active, version, 81);
    if (n < 0) {
        version[0] = 0;
        return errno == ENOENT;
    }
    if (n > 80)
        return 0;
    version[n] = 0;
    Path slot;
    join(slot, root, version);
    return valid_version(version) && directory(slot);
}
/* The kept slot, or "" when there is none. A link left pointing at the active
   version by an interrupted rollback counts as none. */
static void read_previous(char *version, const char *current) {
    ssize_t n = readlink(previous, version, 81);
    Path slot;
    if (n < 1 || n > 80)
        goto none;
    version[n] = 0;
    join(slot, root, version);
    if (valid_version(version) && directory(slot) && strcmp(version, current))
        return;
none:
    version[0] = 0;
}
static int has_entries(const char *p) {
    DIR *d = opendir(p);
    if (!d)
        return 0;
    struct dirent *e;
    int found = 0;
    while (!found && (e = readdir(d)))
        found = strcmp(e->d_name, ".") && strcmp(e->d_name, "..");
    closedir(d);
    return found;
}
/* Before staging, keep only the active slot: at most two slots exist at any time. */
static int prune(const char *keep) {
    Path tmp;
    join(tmp, root, "previous.next");
    if (!remove_link(previous) || !remove_link(tmp))
        return 0;
    DIR *d = opendir(root);
    if (!d)
        return 0;
    struct dirent *e;
    int ok = 1;
    while (ok && (e = readdir(d))) {
        if (!valid_version(e->d_name) || !strcmp(e->d_name, keep))
            continue;
        Path slot;
        join(slot, root, e->d_name);
        ok = remove_tree(slot);
    }
    closedir(d);
    return ok;
}
/* The original beta had two known slots and no owner file. Recognize only
   that layout, with both launch paths resolving through its active link. */
static int legacy(const char *v) {
    if (!aa || strcasecmp(source, AA_SOURCE) || (strcmp(v, "1.0.0") && strcmp(v, "0.13.0-rc.23")) || absent(bin) || absent(plugin) ||
        !absent(owner))
        return 0;
    DIR *d = opendir(root);
    if (!d)
        return 0;
    struct dirent *e;
    int ok = 1;
    while ((e = readdir(d))) {
        const char *s = e->d_name;
        if (strcmp(s, ".") && strcmp(s, "..") && strcmp(s, "active") && strcmp(s, "1.0.0") &&
            strcmp(s, "0.13.0-rc.23"))
            ok = 0;
    }
    closedir(d);
    return ok;
}
static int copy_file(const char *src, const char *dst, size_t *budget) {
    int in = open(src, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (in < 0)
        return 0;
    struct stat st;
    if (fstat(in, &st) || !S_ISREG(st.st_mode) || st.st_size < 0 ||
        (unsigned long long)st.st_size > *budget) {
        close(in);
        return 0;
    }
    int out = open(dst, O_CREAT | O_EXCL | O_WRONLY, (st.st_mode & 0111) ? 0755 : 0644);
    if (out < 0) {
        close(in);
        return 0;
    }
    char block[16384];
    ssize_t n;
    int ok = 1;
    while ((n = read(in, block, sizeof(block))) > 0) {
        if ((size_t)n > *budget || write(out, block, n) != n) {
            ok = 0;
            break;
        }
        *budget -= (size_t)n;
    }
    ok = ok && n == 0 && !fsync(out);
    close(in);
    return !close(out) && ok;
}
static int copy_group(const char *src, const char *dst, int *count, size_t *budget) {
    if (absent(src))
        return 1;
    if (!directory(src) || mkdir(dst, 0755))
        return 0;
    DIR *d = opendir(src);
    if (!d)
        return 0;
    struct dirent *e;
    int ok = 1;
    while (ok && (e = readdir(d))) {
        const char *s = e->d_name;
        if (!strcmp(s, ".") || !strcmp(s, ".."))
            continue;
        if (!part(s, strlen(s)) || ++*count > MAX_FILES) {
            ok = 0;
            break;
        }
        Path a, b;
        join(a, src, s);
        join(b, dst, s);
        ok = copy_file(a, b, budget);
    }
    closedir(d);
    return ok;
}
/* share/ keeps app assets in up to three nested directories below it. */
static int copy_tree(const char *src, const char *dst, int *count, size_t *budget, int depth) {
    if (absent(src))
        return 1;
    if (!directory(src) || mkdir(dst, 0755))
        return 0;
    DIR *d = opendir(src);
    if (!d)
        return 0;
    struct dirent *e;
    int ok = 1;
    while (ok && (e = readdir(d))) {
        const char *s = e->d_name;
        if (!strcmp(s, ".") || !strcmp(s, ".."))
            continue;
        Path a, b;
        join(a, src, s);
        join(b, dst, s);
        if (!part(s, strlen(s)))
            ok = 0;
        else if (directory(a))
            ok = depth < SHARE_DIRS && copy_tree(a, b, count, budget, depth + 1);
        else
            ok = ++*count <= MAX_FILES && copy_file(a, b, budget);
    }
    closedir(d);
    return ok;
}
static int stage(const char *src, const char *version, int *has_plugin) {
    Path tmp, slot;
    join(tmp, root, ".stage");
    join(slot, root, version);
    if (!directory(src) || !remove_tree(tmp) || mkdir(tmp, 0755))
        return 0;
    int count = 0;
    size_t budget = SLOT_BYTES;
    struct statvfs fs;
    if (statvfs(root, &fs))
        return 0;
    unsigned long long space = (unsigned long long)fs.f_bavail * fs.f_frsize;
    if (space <= RESERVE_BYTES)
        return 0;
    if (space - RESERVE_BYTES < budget)
        budget = (size_t)(space - RESERVE_BYTES);
    const char *groups[] = {"bin", "plugin"};
    for (int i = 0; i < 2; i++) {
        Path a, b;
        join(a, src, groups[i]);
        join(b, tmp, groups[i]);
        int before = count;
        if (!copy_group(a, b, &count, &budget))
            return 0;
        if (i == 1)
            *has_plugin = count > before;
    }
    Path a, b;
    join(a, src, "share");
    join(b, tmp, "share");
    if (!copy_tree(a, b, &count, &budget, 0))
        return 0;
    return count && remove_tree(slot) && !rename(tmp, slot);
}
static int uninstall(void) {
    if (!remove_link(active) || (aa && !remove_link(bin)) || !remove_link(plugin))
        return 0;
    /* Detach the directory with its ownership marker before removing files. */
    Path retired;
    if (snprintf(retired, sizeof(retired), "%s.removed.XXXXXX", root) >= (int)sizeof(retired) ||
        !mkdtemp(retired))
        return 0;
    if (rename(root, retired)) {
        rmdir(retired);
        return 0;
    }
    return remove_tree(retired);
}
/* Point active at a slot that already exists, with next + sync + rename. */
static int activate(const char *version, int has_plugin) {
    Path next;
    join(next, root, "next");
    if ((aa && !expose(bin, "bin")) || (has_plugin && !expose(plugin, "plugin")) ||
        !remove_link(next) || symlink(version, next))
        return 0;
    sync();
    if (rename(next, active))
        return 0;
    sync();
    return has_plugin || remove_link(plugin);
}
static int keep_previous(const char *version) {
    Path next;
    join(next, root, "previous.next");
    if (!remove_link(next) || symlink(version, next) || rename(next, previous))
        return 0;
    sync();
    return 1;
}
static int commit_change(int exists, int del, int back, const char *current, const char *before,
                         const char *version, const char *payload) {
    if (!exists && !create_root())
        return FAIL;
    if (!owned() && !write_owner(root))
        return FAIL;
    if (del) {
        /* Removes the active and the kept slot together with the root. */
        if (!uninstall())
            return FAIL;
        sync();
        return 0;
    }
    if (back) {
        /* The abandoned version is removed, so a second rollback finds nothing to restore.
           App data is not rolled back. */
        Path slot, dir;
        join(slot, root, before);
        join(dir, slot, "plugin");
        if (!activate(before, has_entries(dir)) || !remove_link(previous))
            return FAIL;
        sync();
        join(slot, root, current);
        if (!remove_tree(slot))
            perror("removing abandoned app slot");
        sync();
        return 0;
    }
    int has_plugin = 0;
    Path tmp;
    join(tmp, root, ".stage");
    if (!prune(current))
        return FAIL;
    sync();
    if (!stage(payload, version, &has_plugin)) {
        remove_tree(tmp);
        return FAIL;
    }
    /* A private, persistent data directory, kept outside the versioned slots. */
    if (!aa && (!make_dir(DATA, 0755) || !make_dir(data, 0700)))
        return FAIL;
    if (!activate(version, has_plugin))
        return FAIL;
    if (*current && !keep_previous(current)) {
        Path slot;
        join(slot, root, current);
        perror("keeping previous app slot");
        remove_link(previous);
        remove_tree(slot);
    }
    return 0;
}

int main(int argc, char **argv) {
    umask(022);
    if (argc == 4 && !strcmp(argv[1], "compare")) {
        if (!valid_version(argv[2]) || !valid_version(argv[3]))
            return FAIL;
        return compare(argv[2], argv[3]) > 0 ? 0 : NOT_NEWER;
    }
    if (argc != 4 && argc != 6)
        return FAIL;
    const char *op = argv[1];
    id = argv[2];
    source = argv[3];
    int status = !strcmp(op, "status"), del = !strcmp(op, "delete"), purge = !strcmp(op, "purge"),
        install = !strcmp(op, "install"), update = !strcmp(op, "update"), back = !strcmp(op, "rollback");
    if (argc == 4 ? !(status || del || purge || back) : !(install || update))
        return FAIL;
    const char *slash = strchr(source, '/');
    if (!part(id, strlen(id)) || !slash || !part(source, slash - source) ||
        !part(slash + 1, strlen(slash + 1)))
        return FAIL;
    aa = !strcmp(id, "android-auto");
    if (!strcasecmp(id, "EntryAad") || !strcasecmp(id, "MiniExtensions") ||
        (aa && strcasecmp(source, AA_SOURCE) && strcasecmp(source, AA_NATIVE_SOURCE)))
        return FOREIGN;
    if (aa)
        strcpy(root, AA);
    else
        join(root, BASE, id);
    join(active, root, "active");
    join(previous, root, "previous");
    join(owner, root, "owner");
    join(plugin, PLUGINS, aa ? "EntryAad" : id);
    join(data, DATA, id);
    if (aa && purge)
        return FOREIGN;
    strcpy(bin, STORE_FS_ROOT "/opt/aa");
    int lock = open(LOCK, O_CREAT | O_RDWR | O_NOFOLLOW, 0600);
    if (lock < 0 || flock(lock, LOCK_EX))
        return FAIL;
    if (!compatible(plugin, "plugin") || (aa && !compatible(bin, "bin")))
        return FOREIGN;
    if (!aa && !absent(BASE) && !directory(BASE))
        return FOREIGN;
    int exists = !absent(root);
    if (exists && !directory(root))
        return FOREIGN;
    char current[82];
    if (!read_active(current))
        return FOREIGN;
    if (exists && !owned() && !legacy(current))
        return FOREIGN;
    if (!exists && (!absent(plugin) || (aa && !absent(bin))))
        return FOREIGN;
    if (status) {
        if (*current)
            puts(current);
        return 0;
    }
    if (purge) {
        /* App data survives updates and removal until the driver deletes it. */
        if (!remove_tree(data))
            return FAIL;
        sync();
        return 0;
    }
    if (del && !exists)
        return 0;
    char before[82] = "";
    if (*current)
        read_previous(before, current);
    if (back && !*before)
        return NO_PREVIOUS;
    if (update && !*current)
        return FAIL;
    if (install && *current)
        return FAIL;
    if (!del && !back) {
        if (!valid_version(argv[4]))
            return FAIL;
        if (update && compare(argv[4], current) <= 0)
            return NOT_NEWER;
    }
    const char *version = argc == 6 ? argv[4] : NULL;
    const char *payload = argc == 6 ? argv[5] : NULL;
#ifdef STORE_AA_WRITE_WINDOW
    if (aa) {
        struct aa_write_window window = {-1, -1, -1};
        int result = FAIL;
        if (aa_begin_write(&window))
            result = commit_change(exists, del, back, current, before, version, payload);
        return aa_end_write(&window, result);
    }
#endif
    return commit_change(exists, del, back, current, before, version, payload);
}
