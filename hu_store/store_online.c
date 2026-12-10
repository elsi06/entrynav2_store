// Resolve and check GitHub using only the store's leased IPv4 address and DNS.
#include <arpa/inet.h>
#include <arpa/nameser.h>
#include <net/if.h>
#include <ctype.h>
#include <errno.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <resolv.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>



static int resolve(const char *host, const char *source, const char *server, char *address, int list) {
    struct sockaddr_in local = {.sin_family = AF_INET};
    struct sockaddr_in remote = {.sin_family = AF_INET, .sin_port = htons(53)};
    if (inet_pton(AF_INET, source, &local.sin_addr) != 1 ||
        inet_pton(AF_INET, server, &remote.sin_addr) != 1)
        return 0;
    unsigned char query[512], answer[4096];
    int n = res_mkquery(ns_o_query, host, ns_c_in, ns_t_a, NULL, 0, NULL, query, sizeof(query));
    if (n < 0)
        return 0;
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0)
        return 0;
    struct timeval timeout = {.tv_sec = 3};
    int size = -1;
    if (!setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) &&
        !setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, "minihome", sizeof("minihome")) &&
        !bind(fd, (struct sockaddr *)&local, sizeof(local)) &&
        !connect(fd, (struct sockaddr *)&remote, sizeof(remote)) && send(fd, query, n, 0) == n)
        size = recv(fd, answer, sizeof(answer), 0);
    close(fd);
    ns_msg msg;
    if (size < NS_HFIXEDSZ || memcmp(query, answer, 2) || ns_initparse(answer, size, &msg) ||
        !ns_msg_getflag(msg, ns_f_qr) || ns_msg_getflag(msg, ns_f_rcode) ||
        ns_msg_getflag(msg, ns_f_tc) || res_queriesmatch(query, query + n, answer, answer + size) != 1)
        return 0;
    // Follow the question's CNAME chain before selecting address records.
    char owner[NS_MAXDNAME];
    if (strlen(host) >= sizeof(owner)) return 0;
    strcpy(owner, host);
    for (unsigned depth = 0; depth < 16; ++depth) {
        int followed = 0;
        for (int i = 0; i < ns_msg_count(msg, ns_s_an); ++i) {
            ns_rr rr;
            if (ns_parserr(&msg, ns_s_an, i, &rr)) return 0;
            if (ns_rr_type(rr) == ns_t_cname && ns_rr_class(rr) == ns_c_in &&
                !strcasecmp(ns_rr_name(rr), owner)) {
                if (ns_name_uncompress(answer, answer + size, ns_rr_rdata(rr),
                                       owner, sizeof(owner)) < 0) return 0;
                followed = 1;
                break;
            }
        }
        if (!followed) break;
        if (depth == 15) return 0;
    }
    int found = 0;
    for (int i = 0; i < ns_msg_count(msg, ns_s_an); ++i) {
        ns_rr rr;
        if (ns_parserr(&msg, ns_s_an, i, &rr))
            return 0;
        if (!strcasecmp(ns_rr_name(rr), owner) && ns_rr_type(rr) == ns_t_a && ns_rr_class(rr) == ns_c_in && ns_rr_rdlen(rr) == 4 &&
            inet_ntop(AF_INET, ns_rr_rdata(rr), address, INET_ADDRSTRLEN)) {
            if (!list) return 1;
            puts(address);
            found = 1;
        }
    }
    return found;
}

static int mapping_for(const char *host, char *source, char *mapping, size_t capacity) {
    char server[INET_ADDRSTRLEN], address[INET_ADDRSTRLEN];
    FILE *file = fopen("/run/mini-extensions/store-source", "r");
    if (!file) return 0;
    int ok = fscanf(file, "%15s", source) == 1;
    fclose(file);
    if (!ok) return 0;
    file = fopen("/run/mini-extensions/store-dns", "r");
    if (!file) return 0;
    ok = 0;
    for (int i = 0; i < 3 && fscanf(file, "%15s", server) == 1; ++i) {
        if (resolve(host, source, server, address, !mapping)) {
            ok = 1;
            break;
        }
    }
    fclose(file);
    if (ok && mapping) snprintf(mapping, capacity, "%s:443:%s", host, address);
    return ok;
}

static int valid_asset(const char *name) {
    const char *names[] = {"MANIFEST", "MANIFEST.sig", "RELEASE_NOTES.txt", "VERSION", "NOTICE", "LICENSE.md",
                           "MiniExtensions.xml", "MiniExtensions.manifest", "libMiniExtensions.so",
                           "MiniExtensions_ALL_Texts.zip", "MiniExtensions_ALL_Images.zip"};
    for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i)
        if (!strcmp(name, names[i])) return 1;
    return 0;
}

static int https_host(const char *url, char *host, size_t capacity) {
    if (strncmp(url, "https://", 8)) return 0;
    const char *start = url + 8;
    size_t n = strcspn(start, "/");
    if (!n || n >= capacity || start[n] != '/') return 0;
    for (size_t i = 0; i < n; ++i)
        if (!isalnum((unsigned char)start[i]) && start[i] != '-' && start[i] != '.') return 0;
    memcpy(host, start, n);
    host[n] = 0;
    return 1;
}

static int github_host(const char *host) {
    const char suffix[] = ".githubusercontent.com";
    size_t length = strlen(host);
    return !strcmp(host, "github.com") || !strcmp(host, "api.github.com") ||
           (length > sizeof(suffix) - 1 && !strcmp(host + length - (sizeof(suffix)-1), suffix));
}

// Resolve every redirect through the home WLAN, including GitHub's release asset host.
static int fetch_https(char *url, size_t capacity, const char *output, const char *hop) {
    for (int redirect = 0; redirect < 8; ++redirect) {
        char host[254], source[INET_ADDRSTRLEN], mapping[300], reply[8192];
        if (!https_host(url, host, sizeof(host)) || (hop && !github_host(host)) ||
            (!hop && !mapping_for(host, source, mapping, sizeof(mapping)))) return 0;
        int channel[2];
        if (pipe(channel)) return 0;
        pid_t child = fork();
        if (!child) {
            struct rlimit limit = {8 * 1024 * 1024, 8 * 1024 * 1024};
            if (setrlimit(RLIMIT_FSIZE, &limit) || dup2(channel[1], STDOUT_FILENO) < 0) _exit(1);
            close(channel[0]);
            close(channel[1]);
            if (hop) {
                execl(hop, hop, "hop", host, url, output, (char *)0);
                _exit(1);
            }
            execl("/usr/bin/curl", "curl", "-q", "--user-agent", "EntryNav2-Store",
                  "--interface", source, "--noproxy", "*", "--resolve", mapping,
                  "--cacert", "/opt/mini-extensions/store-ca.pem", "--silent", "--fail", "--max-time", "45",
                  "--output", output, "--write-out", "%{http_code}\n%{redirect_url}", url, (char *)0);
            _exit(1);
        }
        close(channel[1]);
        size_t length = 0;
        while (child > 0 && length < sizeof(reply)-1) {
            ssize_t n = read(channel[0], reply+length, sizeof(reply)-1-length);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) break;
            length += (size_t)n;
        }
        close(channel[0]);
        int status;
        if (child < 0) return 0;
        while (waitpid(child, &status, 0) < 0) if (errno != EINTR) return 0;
        if (!WIFEXITED(status) || WEXITSTATUS(status) || length >= sizeof(reply)-1 || length < 4) return 0;
        reply[length] = 0;
        if (!strcmp(reply, "200\n")) return 1;
        if (reply[0] != '3' || reply[3] != '\n' || length-4 >= capacity) return 0;
        strcpy(url, reply+4);
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *program = strrchr(argv[0], '/');
    const char *name = program ? program + 1 : argv[0];
    if (argc == 3 && !strcmp(argv[1], "--addresses")) {
        if (!github_host(argv[2])) return 1;
        char source[INET_ADDRSTRLEN];
        return !mapping_for(argv[2], source, NULL, 0);
    }
    if (!strcmp(name, "aa-fetch")) {
        char hop[512];
        ssize_t used = readlink("/proc/self/exe", hop, sizeof(hop));
        if (used <= 0 || (size_t)used >= sizeof(hop)) return 1;
        hop[used] = 0;
        char *base = strrchr(hop, '/');
        if (!base || (size_t)(base - hop) + sizeof("/access.sh") > sizeof(hop)) return 1;
        strcpy(base, "/access.sh");
        char url[8192];
        if (argc != 3 || strlen(argv[1]) >= sizeof(url)) return 1;
        strcpy(url, argv[1]);
        if (fetch_https(url, sizeof(url), argv[2], hop)) return 0;
        unlink(argv[2]);
        return 1;
    }
    if (!strcmp(name, "store-fetch")) {
        if (argc != 3 || !valid_asset(argv[1])) return 1;
        char url[8192];
        FILE *file = fopen("/opt/entry-store/release-url", "r");
        if (!file) return 1;
        char *line = fgets(url, sizeof(url), file);
        fclose(file);
        if (!line) return 1;
        size_t n = strcspn(url, "\r\n");
        if (!n || n + 2 + strlen(argv[1]) >= sizeof(url)) return 1;
        url[n++] = '/';
        strcpy(url+n, argv[1]);
#ifdef STORE_LAB_FILES
        if (!strncmp(url, "file:///export/", 15)) {
            execl("/usr/bin/curl", "curl", "-q", "--silent", "--fail", "--output", argv[2], url, (char *)0);
            return 1;
        }
#endif
        if (fetch_https(url, sizeof(url), argv[2], 0)) return 0;
        unlink(argv[2]);
        return 1;
    }
    char source[INET_ADDRSTRLEN], mapping[80];
    if (!mapping_for("api.github.com", source, mapping, sizeof(mapping))) return 1;
    execl("/usr/bin/curl", "curl", "-q", "--interface", source, "--noproxy", "*", "--resolve", mapping,
          "--cacert", "/opt/mini-extensions/store-ca.pem", "--fail", "--silent", "--max-time", "12",
          "--output", "/dev/null", "https://api.github.com/zen", (char *)0);
    return 1;
}
