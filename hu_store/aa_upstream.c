// The Android Auto adapter uses the publisher's existing stable GitHub releases.
#include "vendor/cJSON.h"
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define OWNER_REPO "Jiraiya43/EntryNav2-Android-Auto"
#define API "https://api.github.com/repos/" OWNER_REPO "/releases/latest"
#define DOWNLOAD "https://github.com/" OWNER_REPO "/releases/download/v"
#define CACHE "/run/entry-store-aa"
#define OFFER CACHE "/current"
#define MAX_NOTES 8192

enum { ERROR = 1, CURRENT = 2, NEED_CHECK = 3, NETWORK = 4, INVALID = 5, INSTALL_ERROR = 6, FOREIGN = 7 };

static int run_helper(const char *name, char *const args[], const char *stdout_file) {
    char path[PATH_MAX];
    ssize_t len = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (len <= 0 || (size_t)len >= sizeof(path) - 1)
        return -1;
    path[len] = 0;
    char *base = strrchr(path, '/');
    if (!base || (size_t)(base + 1 - path) + strlen(name) >= sizeof(path))
        return -1;
    strcpy(base + 1, name);
    pid_t child = fork();
    if (child < 0)
        return -1;
    if (!child) {
        if (stdout_file) {
            int fd = open(stdout_file, O_CREAT | O_TRUNC | O_WRONLY, 0600);
            if (fd < 0 || dup2(fd, STDOUT_FILENO) < 0)
                _exit(126);
            close(fd);
        }
        execv(path, args);
        _exit(126);
    }
    int status;
    while (waitpid(child, &status, 0) < 0)
        if (errno != EINTR)
            return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

static int fetch(const char *url, const char *out) {
    char *args[] = {"aa-fetch", (char *)url, (char *)out, NULL};
    return run_helper("aa-fetch", args, NULL) == 0;
}

static char *read_text(const char *path, size_t limit) {
    FILE *f = fopen(path, "rb");
    if (!f)
        return NULL;
    struct stat st;
    char *buf = NULL;
    if (!fstat(fileno(f), &st) && S_ISREG(st.st_mode) && st.st_size >= 0 && (size_t)st.st_size <= limit) {
        size_t n = (size_t)st.st_size;
        buf = malloc(n + 1);
        if (buf && (fread(buf, 1, n, f) != n || memchr(buf, 0, n))) {
            free(buf);
            buf = NULL;
        }
        if (buf)
            buf[n] = 0;
    }
    fclose(f);
    return buf;
}

static int valid_version(const char *v) {
    if (!v)
        return 0;
    for (int i = 0; i < 3; ++i) {
        size_t n = strspn(v, "0123456789");
        if (!n || n > 6 || (n > 1 && v[0] == '0'))
            return 0;
        v += n;
        if (i < 2 && *v++ != '.')
            return 0;
    }
    return *v == 0;
}

static int write_text(const char *path, const char *first, const char *second) {
    FILE *f = fopen(path, "wb");
    if (!f)
        return 0;
    int ok = fprintf(f, "%s\n", first) >= 0 && (!second || fputs(second, f) >= 0);
    return fclose(f) == 0 && ok;
}

static char *value(const cJSON *object, const char *key) {
    return cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(object, key));
}

struct release {
    char version[24], name[80], archive[256], checksum[264], expected[65];
    char notes[MAX_NOTES + 1];
};

static void describe(const char *v, struct release *r) {
    strcpy(r->version, v);
    snprintf(r->name, sizeof(r->name), "entrynav2-android-auto-%s-armhf.tar", v);
    snprintf(r->archive, sizeof(r->archive), DOWNLOAD "%s/%s", v, r->name);
    snprintf(r->checksum, sizeof(r->checksum), "%s.sha256", r->archive);
}

static int digest(const char *s) { return s && strlen(s) == 64 && strspn(s, "0123456789abcdef") == 64; }

static int release_info(const char *path, struct release *r) {
    char *data = read_text(path, 1024 * 1024);
    if (!data)
        return 0;
    cJSON *root = cJSON_ParseWithOpts(data, NULL, 1);
    free(data);
    if (!root)
        return 0;
    int ok = 0, archive_count = 0, sha_count = 0;
    const char *tag = value(root, "tag_name");
    const cJSON *assets = cJSON_GetObjectItemCaseSensitive(root, "assets");
    if (!tag || *tag != 'v' || !valid_version(tag + 1) || !cJSON_IsArray(assets) ||
        !cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(root, "draft")) ||
        !cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(root, "prerelease")))
        goto done;
    describe(tag + 1, r);
    const cJSON *asset;
    cJSON_ArrayForEach(asset, assets) {
        const char *url = value(asset, "browser_download_url"), *name = value(asset, "name");
        if (!url || !name)
            continue;
        if (!strcmp(name, r->name)) {
            if (strcmp(url, r->archive))
                goto done;
            ++archive_count;
            const cJSON *d = cJSON_GetObjectItemCaseSensitive(asset, "digest");
            if (d && !cJSON_IsNull(d)) {
                const char *sha = cJSON_GetStringValue(d);
                if (!sha || strncmp(sha, "sha256:", 7) || !digest(sha + 7))
                    goto done;
                strcpy(r->expected, sha + 7);
            }
        } else if (!strcmp(name, strrchr(r->checksum, '/') + 1)) {
            if (strcmp(url, r->checksum))
                goto done;
            ++sha_count;
        }
    }
    if (sha_count != 1 || archive_count != 1)
        goto done;
    const char *body = value(root, "body");
    if (body) {
        size_t j = 0;
        for (; *body && j < MAX_NOTES - 5; ++body) {
            if (*body == '\r')
                continue;
            unsigned char c = (unsigned char)*body;
            if (c >= 32 || c == '\n' || c == '\t')
                r->notes[j++] = *body;
        }
        if (*body) {
            // Cut only between UTF-8 code points when a long release exceeds the reader limit.
            while (j && ((unsigned char)*body & 0xc0) == 0x80) {
                --body;
                --j;
            }
            memcpy(r->notes + j, "\n...", 4);
            j += 4;
        }
        r->notes[j] = 0;
    }
    ok = 1;
done:
    cJSON_Delete(root);
    return ok;
}

static int checksum_file(const char *path, const struct release *r, char sha[65]) {
    char *data = read_text(path, 512);
    if (!data)
        return 0;
    size_t n = strlen(data);
    while (n && (data[n - 1] == '\n' || data[n - 1] == '\r'))
        data[--n] = 0;
    int ok = n == 66 + strlen(r->name) && data[64] == ' ' && (data[65] == ' ' || data[65] == '*') &&
             !strcmp(data + 66, r->name);
    if (ok) {
        memcpy(sha, data, 64);
        sha[64] = 0;
        ok = digest(sha) && (!r->expected[0] || !strcmp(r->expected, sha));
    }
    free(data);
    return ok;
}

static void remove_work(const char *dir) {
    static const char *names[] = {"release.json", "checksum", "archive",  "VERSION",
                                  "NOTES",        "SHA256",   "installed"};
    char path[PATH_MAX];
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
        snprintf(path, sizeof(path), "%s/%s", dir, names[i]);
        unlink(path);
    }
    rmdir(dir);
}

static int publish_offer(const char *dir) {
    char old[PATH_MAX] = {0};
    ssize_t n = readlink(OFFER, old, sizeof(old) - 1);
    const char *next = CACHE "/.current-next";
    unlink(next);
    if (symlink(dir, next) || rename(next, OFFER))
        return 0;
    if (n > 0 && (size_t)n < sizeof(old) - 1 && !strncmp(old, CACHE "/offer.", strlen(CACHE "/offer.")) &&
        !strchr(old + strlen(CACHE "/offer."), '/'))
        remove_work(old);
    return 1;
}

// Consult the same ownership and comparison rules used by the transaction layer.
static int local_status(const char *dir, const char *version, const char *operation) {
    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/installed", dir);
    char *args[] = {"store-install", "status", "android-auto", OWNER_REPO, NULL};
    int rc = run_helper("store-install", args, path);
    char *installed = read_text(path, 80);
    unlink(path);
    if (rc || !installed) {
        free(installed);
        return rc == 3 ? FOREIGN : ERROR;
    }
    installed[strcspn(installed, "\r\n")] = 0;
    int result = 0;
    if (!*installed && !strcmp(operation, "update"))
        result = INSTALL_ERROR;
    if (*installed && !strcmp(operation, "install"))
        result = INSTALL_ERROR;
    if (*installed && !result) {
        char *compare[] = {"store-install", "compare", (char *)version, installed, NULL};
        rc = run_helper("store-install", compare, NULL);
        result = rc == 0 ? 0 : rc == 2 ? CURRENT : ERROR;
    }
    free(installed);
    return result;
}

static int check(void) {
    char dir[] = CACHE "/offer.XXXXXX", p[PATH_MAX], sha[65];
    if (!mkdtemp(dir))
        return ERROR;
    int code = NETWORK;
    struct release r = {0};
    snprintf(p, sizeof(p), "%s/release.json", dir);
    if (!fetch(API, p))
        goto fail;
    if (!release_info(p, &r)) {
        code = INVALID;
        goto fail;
    }
    unlink(p);
    snprintf(p, sizeof(p), "%s/checksum", dir);
    if (!fetch(r.checksum, p))
        goto fail;
    if (!checksum_file(p, &r, sha)) {
        code = INVALID;
        goto fail;
    }
    unlink(p);
    code = ERROR;
    snprintf(p, sizeof(p), "%s/VERSION", dir);
    if (!write_text(p, r.version, NULL))
        goto fail;
    snprintf(p, sizeof(p), "%s/NOTES", dir);
    if (!write_text(p, r.version, r.notes))
        goto fail;
    snprintf(p, sizeof(p), "%s/SHA256", dir);
    if (!write_text(p, sha, NULL))
        goto fail;
    int status = local_status(dir, r.version, "check");
    if (!publish_offer(dir))
        goto fail;
    return status;
fail:
    remove_work(dir);
    return code;
}

static int apply(const char *op, const char *version) {
    if (!valid_version(version))
        return NEED_CHECK;
    char *offered = read_text(OFFER "/VERSION", 80), *sha = read_text(OFFER "/SHA256", 80);
    if (offered)
        offered[strcspn(offered, "\n")] = 0;
    if (sha)
        sha[strcspn(sha, "\n")] = 0;
    int matches = offered && !strcmp(version, offered) && digest(sha);
    free(offered);
    if (!matches) {
        free(sha);
        return NEED_CHECK;
    }
    char dir[] = CACHE "/action.XXXXXX", p[PATH_MAX];
    if (!mkdtemp(dir)) {
        free(sha);
        return ERROR;
    }
    struct release r = {0};
    describe(version, &r);
    snprintf(p, sizeof(p), "%s/archive", dir);
    int code = local_status(dir, version, op);
    if (!code && !fetch(r.archive, p))
        code = NETWORK;
    if (!code) {
        char *args[] = {"aa-install", (char *)op, (char *)version, p, sha, NULL};
        int status = run_helper("aa-install", args, NULL);
        code = status == 0 ? 0 : status == 2 ? CURRENT : status == 3 ? FOREIGN : INSTALL_ERROR;
    }
    free(sha);
    remove_work(dir);
    return code;
}

int main(int argc, char **argv) {
    if (argc < 2)
        return ERROR;
    umask(077);
    if (mkdir(CACHE, 0700) && errno != EEXIST)
        return ERROR;
    int fd = open(CACHE "/lock", O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (fd < 0 || flock(fd, LOCK_EX | LOCK_NB))
        return ERROR;
    if (!strcmp(argv[1], "check") && argc == 2)
        return check();
    if ((!strcmp(argv[1], "install") || !strcmp(argv[1], "update")) && argc == 3)
        return apply(argv[1], argv[2]);
    if (!strcmp(argv[1], "delete") && argc == 2) {
        char *args[] = {"aa-install", "delete", NULL};
        int rc = run_helper("aa-install", args, NULL);
        return rc == 0 ? 0 : rc == 3 ? FOREIGN : INSTALL_ERROR;
    }
    return ERROR;
}
