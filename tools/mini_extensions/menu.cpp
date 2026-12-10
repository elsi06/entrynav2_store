// Native front end for the offline home-Wi-Fi helper on EntryEvo.
#include "bmw_framework.hpp"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <glob.h>
#include <sys/stat.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
extern "C" int PKCS5_PBKDF2_HMAC_SHA1(const char *, int, const unsigned char *, int, int, int,
                                      unsigned char *);

#ifdef STORE_EMBEDDED_WIFI
const char *appToolDirectory();
#endif

namespace {
using namespace evo::app;
bmw::PluginApp *instance;
const char profiles[] = "/var/local/data/mini-extensions";
struct SavedNetwork {
    char hex[65];
    char name[33];
};
SavedNetwork savedRows[6], profile;
size_t savedPage;
bool editingProfile, deletingProfile;
struct Network {
    char ssid[33];
    size_t size;
};
Network networks[64], selected;
size_t count, page;
char password[64];
size_t length;
pid_t child;
AppRunnable refresh;
bool scanning, active;

void pollWorker(void *);

void clearPassword() {
    volatile char *p = password;
    for (size_t i = 0; i < sizeof(password); ++i)
        p[i] = 0;
    length = 0;
}

void model(unsigned id, const char *value) {
    unsigned short text[192] = {};
    // Labels are UTF-8. Invalid bytes in a broadcast SSID display as a replacement.
    size_t n = 0;
    const unsigned char *p = reinterpret_cast<const unsigned char *>(value);
    while (*p && n + 2 < sizeof(text) / sizeof(*text)) {
        unsigned c = *p++;
        if (c >= 128) {
            unsigned bytes = c < 224 ? 1 : c < 240 ? 2 : 3;
            unsigned v = c & (bytes == 1 ? 31 : bytes == 2 ? 15 : 7);
            unsigned i = 0;
            while (i < bytes && (*p & 192) == 128) {
                v = (v << 6) | (*p++ & 63);
                ++i;
            }
            c = i == bytes && c >= 194 && c < 245 && v <= 0x10ffff && !(v >= 0xd800 && v <= 0xdfff)
                    ? v
                    : 0xfffd;
        }
        if (c >= 0x10000) {
            c -= 0x10000;
            text[n++] = 0xd800 + (c >> 10);
            c = 0xdc00 + (c & 1023);
        }
        text[n++] = c < 32 ? 0xfffd : c;
    }
    instance->updateModel(id, bmw::BasicString<unsigned short>(text));
}

bool busy() {
    if (!child)
        return false;
    const pid_t result = waitpid(child, nullptr, WNOHANG);
    if (result == 0 || (result < 0 && errno == EINTR))
        return true;
    child = 0;
    return false;
}

bool launch(const char *op, const char *hex = nullptr, const char *key = "") {
    if (child)
        return false;
#ifdef STORE_EMBEDDED_WIFI
    const char *dir = appToolDirectory();
    if (!dir)
        return false;
    char helper[256];
    snprintf(helper, sizeof(helper), "%s/wifi.sh", dir);
#else
    const char helper[] = "/opt/mini-extensions/wifi.sh";
#endif
    int input[2];
    if (pipe(input))
        return false;
    // At most 65 bytes; populate before spawning so the HMI never waits for a reader.
    size_t size = strlen(key);
    bool ok = write(input[1], key, size) == static_cast<ssize_t>(size);
    close(input[1]);
    posix_spawn_file_actions_t files;
    if (posix_spawn_file_actions_init(&files)) {
        close(input[0]);
        return false;
    }
    char *args[] = {const_cast<char *>(helper), const_cast<char *>(op), const_cast<char *>(hex),
                    nullptr};
    pid_t pid;
    ok = ok && !posix_spawn_file_actions_adddup2(&files, input[0], STDIN_FILENO) &&
         !posix_spawn_file_actions_addclose(&files, input[0]) &&
         !posix_spawn(&pid, helper, &files, nullptr, args, environ);
    posix_spawn_file_actions_destroy(&files);
    close(input[0]);
    if (ok) {
        child = pid;
        scanning = !strcmp(op, "scan");
        postRunnable(instance, refresh, 500);
    }
    return ok;
}

bool line(const char *path, char *buf, size_t size) {
    FILE *f = fopen(path, "r");
    if (!f)
        return false;
    bool ok = fgets(buf, size, f) != nullptr;
    fclose(f);
    if (ok)
        buf[strcspn(buf, "\r\n")] = 0;
    return ok;
}

void status(const char *note = nullptr) {
    char text[160] = {};
    if (note)
        model(40, note);
    else if (child)
        model(40, "Bitte warten …");
    else if (line("/run/mini-extensions/message", text, sizeof(text)))
        model(40, text);
    else
        model(40, "Heim-WLAN bereit");
    char ip[32] = {};
    if (line("/run/mini-extensions/lease", ip, sizeof(ip)))
        snprintf(text, sizeof(text), "IP: %s", ip);
    else
        snprintf(text, sizeof(text), "Keine WLAN-Adresse");
    model(41, text);
}

int digit(char c) {
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    if (c >= 'A' && c <= 'F')
        return c - 'A' + 10;
    return -1;
}

bool decode(const char *s, Network &net) {
    net = {};
    while (*s && net.size < 32) {
        char c = *s++;
        if (c == '\\') {
            c = *s++;
            if (c == 'x' && s[0] && s[1] && digit(s[0]) >= 0 && digit(s[1]) >= 0) {
                c = digit(s[0]) * 16 + digit(s[1]);
                s += 2;
            } else if (c != '\\' && c != '"')
                return false;
        }
        if (!c)
            return false;
        net.ssid[net.size++] = c;
    }
    return !*s && net.size;
}

void loadNetworks() {
    count = 0;
    FILE *f = fopen("/run/mini-extensions/scan", "r");
    if (!f)
        return;
    char row[512];
    while (count < 64 && fgets(row, sizeof(row), f)) {
        char *flags = row;
        for (int n = 0; n < 3 && flags; ++n) {
            flags = strchr(flags, '\t');
            if (flags)
                ++flags;
        }
        if (!flags)
            continue;
        char *name = strchr(flags, '\t');
        if (!name)
            continue;
        *name++ = 0;
        if (!strstr(flags, "PSK"))
            continue;
        name[strcspn(name, "\r\n")] = 0;
        Network net;
        if (!decode(name, net))
            continue;
        size_t i = 0;
        while (i < count && strcmp(networks[i].ssid, net.ssid))
            ++i;
        if (i == count)
            networks[count++] = net;
    }
    fclose(f);
}

void list() {
    loadNetworks();
    if (page >= count)
        page = 0;
    model(42, child ? "Suche läuft …" : count ? "Netz auswählen" : "Keine WPA-PSK-Netze");
    for (unsigned i = 0; i < 6; ++i)
        model(50 + i, page + i < count ? networks[page + i].ssid : "–");
}

bool autoEnabled() {
    char path[160];
    snprintf(path, sizeof(path), "%s/auto/%s", profiles, profile.hex);
    return access(path, F_OK) == 0;
}

void showProfile() {
    model(549, profile.name);
    model(550, autoEnabled() ? "Automatisch verbinden: ein" : "Automatisch verbinden: aus");
}

bool readProfileName(const char *path, SavedNetwork &entry) {
    const char *hex = strrchr(path, '/') + 1;
    const size_t n = strlen(hex);
    struct stat st;
    if (!n || n > 64 || n % 2 || strspn(hex, "0123456789abcdef") != n ||
        lstat(path, &st) || !S_ISREG(st.st_mode))
        return false;
    strcpy(entry.hex, hex);
    for (size_t i = 0; i < n; i += 2) {
        char c = digit(hex[i]) * 16 + digit(hex[i+1]);
        entry.name[i/2] = c ? c : '?';
    }
    return true;
}

void listProfiles() {
    glob_t paths = {};
    glob("/var/local/data/mini-extensions/[0-9a-f]*", 0, nullptr, &paths);
    size_t count = 0;
    memset(savedRows, 0, sizeof(savedRows));
    for (size_t i = 0; i < paths.gl_pathc; ++i) {
        SavedNetwork item = {};
        if (!readProfileName(paths.gl_pathv[i], item))
            continue;
        if (count >= savedPage && count - savedPage < 6)
            savedRows[count - savedPage] = item;
        ++count;
    }
    globfree(&paths);
    if (savedPage && savedPage >= count) {
        savedPage = 0;
        listProfiles();
        return;
    }
    model(541, count ? "Netz auswählen" : "Keine gespeicherten WLANs");
    for (unsigned i = 0; i < 6; ++i)
        model(542 + i, savedRows[i].hex[0] ? savedRows[i].name : "–");
}

void pollWorker(void *) {
    if (!active)
        return;
    if (busy()) {
        postRunnable(instance, refresh, 500);
        return;
    }
    if (scanning)
        list();
    if (editingProfile)
        showProfile();
    if (deletingProfile) {
        deletingProfile = false;
        listProfiles();
    }
    status();
}

void connect(bool saved) {
    char hex[65] = {}, key[65] = {};
    unsigned char derived[32] = {};
    for (size_t i = 0; i < selected.size; ++i)
        snprintf(hex + i * 2, 3, "%02x", static_cast<unsigned char>(selected.ssid[i]));
    if (!saved) {
        if (length < 8 || !PKCS5_PBKDF2_HMAC_SHA1(
                              password, length, reinterpret_cast<const unsigned char *>(selected.ssid),
                              selected.size, 4096, 32, derived)) {
            model(44, "8 bis 63 Zeichen erforderlich");
            return;
        }
        for (size_t i = 0; i < 32; ++i)
            snprintf(key + i * 2, 3, "%02x", derived[i]);
    }
    bool ok = launch("connect", hex, key);
    clearPassword();
    volatile char *k = key;
    for (size_t i = 0; i < sizeof(key); ++i)
        k[i] = 0;
    volatile unsigned char *d = derived;
    for (size_t i = 0; i < sizeof(derived); ++i)
        d[i] = 0;
    instance->triggerEvent(6011);
    status(ok ? "Verbindung wird aufgebaut …" : "Vorgang läuft oder Start fehlgeschlagen");
}

void passwordStatus() {
    char text[64];
    snprintf(text, sizeof(text), "Schlüssel: %u Zeichen", static_cast<unsigned>(length));
    model(44, text);
}

void dispatch(int id) {
    if (id == 300 || id == 307) {
        editingProfile = false;
        savedPage = id == 300 ? 0 : savedPage + 6;
        if (id == 300)
            instance->triggerEvent(6070);
        listProfiles();
    } else if (id >= 301 && id <= 306) {
        if (!savedRows[id - 301].hex[0])
            return;
        profile = savedRows[id - 301];
        editingProfile = true;
        showProfile();
        status();
        instance->triggerEvent(6071);
    } else if (id == 308 || id == 309) {
        const char *op = id == 308 ? "connect" : autoEnabled() ? "auto-off" : "auto-on";
        status(launch(op, profile.hex) ? "Bitte warten …" : "Vorgang läuft");
    } else if (id == 310 || id == 311) {
        instance->triggerEvent(id == 310 ? 6072 : 6071);
    } else if (id == 312) {
        if (launch("forget", profile.hex)) {
            deletingProfile = true;
            editingProfile = false;
            instance->triggerEvent(6070);
        }
    } else if (id == 2) {
#ifdef STORE_EMBEDDED_WIFI
        confirmStoreTrial();
#endif
        clearPassword();
        instance->triggerEvent(6010);
    } else if (id == 20) {
        clearPassword();
        instance->triggerEvent(6011);
        status();
    } else if (id == 21) {
        page = 0;
        launch("scan");
        instance->triggerEvent(6012);
        list();
    } else if (id == 806) {
        bool ok = launch("internet");
        status(ok ? "Prüfung läuft …" : "Vorgang läuft");
    } else if (id == 22)
        status();
    else if (id == 23) {
        bool ok = launch("off");
        status(ok ? "WLAN wird getrennt" : "Vorgang läuft");
    } else if (id == 36) {
        page += 6;
        list();
    } else if (id >= 30 && id < 36 && page + id - 30 < count) {
        selected = networks[page + id - 30];
        clearPassword();
        model(43, selected.ssid);
        instance->triggerEvent(6013);
    } else if (id == 24 || id == 26)
        connect(id == 24);
    else if (id == 25 || id == 64) {
        instance->triggerEvent(6014);
        passwordStatus();
    } else if (id >= 60 && id <= 63) {
        instance->triggerEvent(6015 + id - 60);
        passwordStatus();
    } else if (id == 65) {
        if (length)
            password[--length] = 0;
        passwordStatus();
    } else if (id >= 132 && id <= 226 && length < 63) {
        password[length++] = id - 100;
        passwordStatus();
    }
}

template <int id> bool action(void *, const bmw::Parcel &) {
    dispatch(id);
    return true;
}
bool init(bmw::PluginApp *app) {
    active = true;
    makeRunnable(refresh, pollWorker);
#include "actions.inc"
    bool ok = app->onInit();
    if (ok && access("/var/local/data/mini-extensions/auto", F_OK) == 0)
        launch("restore");
    return ok;
}
void finalize(bmw::PluginApp *app) {
    active = false;
    clearPassword();
    app->onFinalize();
}
void report(bmw::PluginApp *, unsigned code, const bmw::BasicString<char> &) {
    fprintf(stderr, "MiniExtensions: menu error %u\n", code);
}
bmw::PluginApp *create(bmw::IDispatcher &dispatcher, const char *name, const bmw::Bundle &params,
                       const bmw::Bundle &config) {
    if (instance)
        return nullptr;
    const PluginAppHooks hooks = {init, report, finalize};
    void *base = nullptr;
    instance = newPluginApp(dispatcher, name, params, config, hooks, &base);
    return instance;
}
void destroy(void *app) {
    if (app && app == instance) {
        deletePluginApp(instance);
        instance = nullptr;
    }
}
} // namespace

extern "C" {
struct PluginDescriptor {
    unsigned short major, minor;
    const char *name;
    const char *vendor;
    unsigned interfaceVersion;
    decltype(&create) createApp;
    decltype(&destroy) destroyApp;
};
__attribute__((visibility("default"))) PluginDescriptor pluginAppInfo = {
    1, 0, "MiniExtensions", "EntryEvo", 1, create, destroy};
}
