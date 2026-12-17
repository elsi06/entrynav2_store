// Native front end for the offline home-Wi-Fi helper on EntryEvo.
#include "bmw_framework.hpp"
#include "store_texts.h"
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
bool visiblePassword, editedPassword;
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

// Fixed list component IDs from build.py.
const unsigned NetworkRows = 2200, NetworkMore = 2206, SavedRows = 2210, SavedMore = 2216;
// Last visibility sent per list control, sent again once a re-entered list settled.
bool shown[2][7];
void show(unsigned component, bool visible) {
    const bool saved = component >= SavedRows;
    shown[saved][component - (saved ? SavedRows : NetworkRows)] = visible;
    instance->setProperty(component, 3, bmw::Parcel(visible));
}
AppRunnable settle;
bool settling;
void settled(void *) {
    settling = false;
    if (!active)
        return;
    for (unsigned i = 0; i < 7; ++i) {
        instance->setProperty(NetworkRows + i, 3, bmw::Parcel(shown[0][i]));
        instance->setProperty(SavedRows + i, 3, bmw::Parcel(shown[1][i]));
    }
}
// Entering a state again restores what it showed when the driver left it.
void enterList(unsigned event) {
    instance->triggerEvent(event);
    if (!settling) {
        settling = true;
        postRunnable(instance, settle, 600);
    }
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

using namespace storetext;
// Fixed texts go to textIdModel rows, which the HMI shows in the iDrive language (store_texts.h).
void textId(unsigned id, unsigned text) {
    instance->updateModel(id, bmw::TextID(text));
}

// A signed Store update replaces only the plugin slot, so head units that installed Store 0.2.4 or
// older keep that wifi.sh, which reports these German texts instead of @key.
unsigned legacyMessage(const char *text) {
    static const struct {
        const char *text;
        unsigned id;
    } known[] = {
        {"Heim-WLAN deaktiviert", T_WIFI_DISABLED},
        {"WLAN-Suche fehlgeschlagen", T_WIFI_SCAN_FAILED},
        {"Suche abgeschlossen", T_WIFI_SCAN_DONE},
        {"Internetzugriff gespeichert", T_WIFI_ACCESS_SAVED},
        {"Internetzugriff konnte nicht gesetzt werden", T_WIFI_ACCESS_FAILED},
        {"GitHub über Heim-WLAN erreichbar", T_WIFI_GITHUB_OK},
        {"GitHub über Heim-WLAN nicht erreichbar", T_WIFI_GITHUB_FAILED},
        {"Automatisch verbinden: ein", T_WIFI_AUTO_ON},
        {"Automatisch verbinden: aus", T_WIFI_AUTO_OFF},
        {"WLAN gelöscht", T_WIFI_DELETED},
        {"WLAN-Schlüssel erforderlich", T_WIFI_KEY_REQUIRED},
        {"Anmeldung fehlgeschlagen. Schlüssel oder Empfang prüfen.", T_WIFI_LOGIN_FAILED},
        {"WLAN verbunden, DHCP fehlgeschlagen", T_WIFI_DHCP_FAILED},
        {"Keine DHCP-Adresse", T_WIFI_NO_DHCP},
        {"Verbunden", T_WIFI_CONNECTED},
    };
    for (const auto &entry : known)
        if (!strcmp(entry.text, text))
            return entry.id;
    return 0;
}

void status(unsigned note = 0) {
    char text[160] = {};
    unsigned shown = note;
    // wifi.sh names its last result as @key.
    if (!shown && child)
        shown = T_WIFI_WAIT;
    if (!shown && line("/run/mini-extensions/message", text, sizeof(text)))
        shown = text[0] == '@' ? lookup(text) : legacyMessage(text);
    textId(40, shown ? shown : T_WIFI_READY);
    char ip[32] = {};
    snprintf(text, sizeof(text), "IP: %s", line("/run/mini-extensions/lease", ip, sizeof(ip)) ? ip : "\xe2\x80\x93");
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
    textId(42, child ? T_WIFI_SEARCHING : count ? T_WIFI_SELECT : T_WIFI_NONE_FOUND);
    for (unsigned i = 0; i < 6; ++i) {
        model(50 + i, page + i < count ? networks[page + i].ssid : "–");
        show(NetworkRows + i, page + i < count);
    }
    show(NetworkMore, count > 6);
}

bool autoEnabled() {
    char path[160];
    snprintf(path, sizeof(path), "%s/auto/%s", profiles, profile.hex);
    return access(path, F_OK) == 0;
}

void showProfile() {
    model(549, profile.name);
    textId(550, autoEnabled() ? T_WIFI_AUTO_ON : T_WIFI_AUTO_OFF);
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
    textId(541, count ? T_WIFI_SELECT : T_WIFI_NO_SAVED);
    for (unsigned i = 0; i < 6; ++i) {
        model(542 + i, savedRows[i].hex[0] ? savedRows[i].name : "–");
        show(SavedRows + i, savedRows[i].hex[0]);
    }
    show(SavedMore, count > 6);
}

void showAccess() {
    char mode[16] = "github";
    line("/var/local/data/mini-extensions/access-mode", mode, sizeof(mode));
    instance->updateModel(555, !strcmp(mode,"github"));
    instance->updateModel(557, !strcmp(mode,"full"));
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
#ifdef STORE_EMBEDDED_WIFI
    showAccess();
#endif
    if (editingProfile)
        showProfile();
    if (deletingProfile) {
        deletingProfile = false;
        listProfiles();
    }
    status();
}

void showPassword() {
    textId(45, visiblePassword ? T_WIFI_HIDE_PASSWORD : T_WIFI_SHOW_PASSWORD);
    if (visiblePassword && length)
        model(46, password);
    else if (length) {
        char masked[64] = {};
        memset(masked, '*', length);
        model(46, masked);
    } else
        model(46, "");
}

void forgetPassword() {
    clearPassword();
    editedPassword = false;
    visiblePassword = false;
    model(44, "");
    showPassword();
}

bool networkFocus(void *, const bmw::Parcel &value) {
    if (!parcelBool(value)) {
        visiblePassword = false;
        showPassword();
    }
    return true;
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
            status(T_WIFI_PASSWORD_LENGTH);
            return;
        }
        for (size_t i = 0; i < 32; ++i)
            snprintf(key + i * 2, 3, "%02x", derived[i]);
    }
    bool ok = launch("connect", hex, key);
    if (ok) {
        forgetPassword();
        instance->triggerEvent(6011);
    }
    volatile char *k = key;
    for (size_t i = 0; i < sizeof(key); ++i)
        k[i] = 0;
    volatile unsigned char *d = derived;
    for (size_t i = 0; i < sizeof(derived); ++i)
        d[i] = 0;
    status(ok ? T_WIFI_CONNECTING : T_WIFI_BUSY_OR_FAILED);
}

// The result action carries the complete UTF-16 string when the driver selects OK.
bool acceptPassword(void *, const bmw::Parcel &value) {
    const unsigned short empty[] = {0};
    bmw::BasicString<unsigned short> input(empty);
    value.readWString(input);
    editedPassword = true;
    clearPassword();
    const unsigned short *p = input.raw();
    while (p && *p) {
        unsigned c = *p++;
        if (c >= 0xd800 && c <= 0xdbff && *p >= 0xdc00 && *p <= 0xdfff)
            c = 0x10000 + ((c - 0xd800) << 10) + (*p++ - 0xdc00);
        const size_t bytes = c < 128 ? 1 : c < 2048 ? 2 : c < 65536 ? 3 : 4;
        if (c < 32 || c == 127 || (c >= 0xd800 && c <= 0xdfff) || length + bytes > 63) {
            clearPassword();
            break;
        }
        if (bytes == 1)
            password[length++] = static_cast<char>(c);
        else {
            password[length++] = static_cast<char>((bytes == 2 ? 0xc0 : bytes == 3 ? 0xe0 : 0xf0) |
                                                   (c >> ((bytes - 1) * 6)));
            for (size_t shift = bytes - 1; shift; --shift)
                password[length++] = static_cast<char>(0x80 | ((c >> ((shift - 1) * 6)) & 63));
        }
    }
    visiblePassword = false;
    showPassword();
    status(length >= 8 ? T_WIFI_PASSWORD_SET : T_WIFI_PASSWORD_LENGTH);
    instance->triggerEvent(6013);
    return true;
}

void dispatch(int id) {
    if (id == 313) {
        showAccess();
        status();
        instance->triggerEvent(6073);
    } else if (id == 314 || id == 315) {
        char mode[16] = "github";
        line("/var/local/data/mini-extensions/access-mode", mode, sizeof(mode));
        const char *choice = id == 314 ? "github" : "full";
        status(launch("set-access", !strcmp(mode,choice) ? "off" : choice) ? T_WIFI_WAIT : T_WIFI_BUSY);
        showAccess();
    } else if (id == 300 || id == 307) {
        editingProfile = false;
        savedPage = id == 300 ? 0 : savedPage + 6;
        if (id == 300)
            enterList(6070);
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
        status(launch(op, profile.hex) ? T_WIFI_WAIT : T_WIFI_BUSY);
    } else if (id == 310 || id == 311) {
        instance->triggerEvent(id == 310 ? 6072 : 6071);
    } else if (id == 312) {
        if (launch("forget", profile.hex)) {
            deletingProfile = true;
            editingProfile = false;
            enterList(6070);
        }
    } else if (id == 2) {
#ifdef STORE_EMBEDDED_WIFI
        confirmStoreTrial();
#endif
        forgetPassword();
        instance->triggerEvent(6010);
    } else if (id == 20) {
        forgetPassword();
        instance->triggerEvent(6011);
        status();
    } else if (id == 21) {
        page = 0;
        launch("scan");
        enterList(6012);
        list();
    } else if (id == 806) {
        bool ok = launch("internet");
        status(ok ? T_WIFI_CHECKING : T_WIFI_BUSY);
    } else if (id == 22)
        status();
    else if (id == 23) {
        bool ok = launch("off");
        status(ok ? T_WIFI_DISCONNECTING : T_WIFI_BUSY);
    } else if (id == 36) {
        page += 6;
        list();
    } else if (id >= 30 && id < 36 && page + id - 30 < count) {
        selected = networks[page + id - 30];
        forgetPassword();
        model(43, selected.ssid);
        instance->triggerEvent(6013);
    } else if (id == 24)
        connect(!editedPassword);
    else if (id == 25) {
        visiblePassword = false;
        showPassword();
        model(44, password);
        instance->triggerEvent(6014);
    } else if (id == 28) {
        visiblePassword = !visiblePassword && length;
        showPassword();
        if (!length)
            status(T_WIFI_PASSWORD_FIRST);
    }
}

template <int id> bool action(void *, const bmw::Parcel &) {
    dispatch(id);
    return true;
}
bool init(bmw::PluginApp *app) {
    active = true;
    makeRunnable(refresh, pollWorker);
    makeRunnable(settle, settled);
    addAction(app, 7026, acceptPassword);
    addAction(app, 7027, action<27>);
    addStateHandler(app, 13, 1, networkFocus);
#include "actions.inc"
    bool ok = app->onInit();
#ifdef STORE_EMBEDDED_WIFI
    storeLog(ok ? "loaded" : "failed to initialise");
#endif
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
