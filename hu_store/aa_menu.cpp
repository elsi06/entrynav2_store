#include "bmw_framework.hpp"
#include "release_notes.hpp"
#include "store_texts.h"
#include "version_order.h"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
const char *appToolDirectory();

namespace {
struct App {
    const char *id, *name, *repository;
    bool upstream;
};
const App catalog[] = {
#include "app_entries.inc"
};
char userId[49], userName[96], userRepository[192], runningId[49], runningName[96];
const App userApp = {userId, userName, userRepository, false};
const App *selected = catalog;
bmw::PluginApp *instance;
evo::app::AppRunnable poll;
pid_t child;
const char *operation;
bool showAfterCheck;
// Text ID of the status row, 0 when there is nothing to report (store_texts.h).
unsigned status;
char offered[64], previous[64];
// The permission review binds its approval to the manifest digest it showed.
int reviewAction;
char reviewDigest[72];

using namespace storetext;
void text(unsigned id, const char *s) {
    updateText(instance, id, s);
}
// The HMI shows a text ID in the language set in iDrive. Only textIdModel models accept one.
void textId(unsigned id, unsigned text) {
    instance->updateModel(id, bmw::TextID(text));
}
void metadataPath(char *path, size_t capacity, const char *name) {
    if (selected->upstream)
        snprintf(path, capacity, "/run/entry-store-aa/current/%s", name);
    else
        snprintf(path, capacity, "/run/entry-store-app-offers/%s/%s", selected->id, name);
}
void slotLink(char *value, size_t capacity, const char *name) {
    char path[192];
    if (selected == catalog)
        snprintf(path, sizeof(path), "/opt/entry-store-aa/%s", name);
    else
        snprintf(path, sizeof(path), "/opt/entry-store-apps/%s/%s", selected->id, name);
    ssize_t n = readlink(path, value, capacity - 1);
    value[n > 0 ? n : 0] = 0;
}
bool exists(const char *path) {
    struct stat info;
    return !lstat(path, &info);
}
// Another installer owns the app: the Store has no slot directory, but its files are in place.
bool installedElsewhere() {
    char path[192];
    if (selected == catalog)
        return !exists("/opt/entry-store-aa") &&
               (exists("/opt/aa") || exists("/opt/hmi/data/ro/Plugins/EntryAad"));
    snprintf(path, sizeof(path), "/opt/entry-store-apps/%s", selected->id);
    if (exists(path))
        return false;
    snprintf(path, sizeof(path), "/opt/hmi/data/ro/Plugins/%s", selected->id);
    return exists(path);
}
bool hasAppData() {
    char path[192];
    snprintf(path, sizeof(path), "/var/local/data/entry-store-apps/%s", selected->id);
    struct stat info;
    return !selected->upstream && !lstat(path, &info) && S_ISDIR(info.st_mode);
}
// Component IDs of the app screen, in their order on screen (build_image.py).
enum : unsigned {
    VersionLabel = 2912,
    StatusLabel = 2913,
    RestartButton = 3773,  // store_update_layout.py puts it above the others
    InstallButton = 2914,
    UpdateButton,
    CheckButton,
    NotesButton,
    DescriptionButton,
    PreviousButton,
    DeleteButton,
    DataButton,
};
const unsigned VisibleProperty = 3;
// setProperty is a synchronous HMI call. Send a visibility only when it changes, so an action stays
// short and the driver's next press is not dropped. settled() forgets the cache to send all again.
struct Shown {
    unsigned component;
    signed char visible;
};
Shown shown[12];
void forgetShown() {
    for (Shown &entry : shown)
        entry.visible = -1;
}
void show(unsigned component, bool visible) {
    // Slots fill in order, so a component's own slot comes before the first free one.
    Shown *slot = nullptr;
    for (Shown &entry : shown) {
        if (entry.component == component || !entry.component) {
            slot = &entry;
            break;
        }
    }
    if (slot && slot->component == component && slot->visible == visible)
        return;
    if (slot) {
        slot->component = component;
        slot->visible = visible;
    }
    instance->setProperty(component, VisibleProperty, bmw::Parcel(visible));
}
char installed[64];
bool external;
bool updateOffered() {
    return *installed && *offered && version_compare(offered, installed) > 0;
}
char drawn[320];
// Returns true when the screen content changed since the last draw.
bool redraw() {
    char path[192], label[160];
    slotLink(installed, sizeof(installed), "active");
    // store-install keeps one replaced slot behind this link for a manual rollback.
    slotLink(previous, sizeof(previous), "previous");
    if (!strcmp(previous, installed))
        previous[0] = 0;
    metadataPath(path, sizeof(path), "VERSION");
    offered[0] = 0;
    FILE *f = fopen(path, "r");
    if (f) {
        if (fgets(offered, sizeof(offered), f))
            offered[strcspn(offered, "\r\n")] = 0;
        fclose(f);
    }
    external = !*installed && installedElsewhere();
    const bool newer = updateOffered();
    text(926, selected->name);
    // A translated state, then the versions it refers to without words, so the HMI can show the
    // state in the iDrive language (only fixed texts can be translated).
    unsigned state = T_APP_INSTALLED;
    const char *from = installed, *to = "";
    if (external || !*installed) {
        state = external ? T_APP_EXTERNAL : *offered ? T_APP_READY_TO_INSTALL : T_APP_NOT_INSTALLED;
        // The other installer's version is unknown; a release number alone would look like it.
        from = external ? "" : offered;
    } else if (newer) {
        state = T_APP_UPDATE_AVAILABLE;
        to = offered;
    } else if (*offered && !version_compare(offered, installed)) {
        state = T_APP_UP_TO_DATE;
    }
    textId(910, state);
    snprintf(label, sizeof(label), *to ? "%s \xe2\x86\x92 %s" : "%s", from, to);
    text(911, label);
    show(VersionLabel, *from);
    textId(927, status ? status : 938);
    show(StatusLabel, status);
    // Offer only what the installer would accept in the current state.
    show(RestartButton, canRestartAndroidAuto());
    show(InstallButton, !*installed && !external && *offered);
    show(UpdateButton, newer);
    show(CheckButton, true);
    show(NotesButton, *offered);
    show(DescriptionButton, true);
    show(PreviousButton, *previous);
    show(DeleteButton, *installed);
    show(DataButton, hasAppData());
    char now[sizeof(drawn)];
    snprintf(now, sizeof(now), "%s|%s|%s|%s|%u|%d|%d|%d|%d", selected->id, installed, offered, previous, status,
             external, canRestartAndroidAuto(), newer, hasAppData());
    const bool changed = strcmp(now, drawn) != 0;
    memcpy(drawn, now, sizeof(drawn));
    return changed;
}
bool readLine(const char *name, char *value, size_t capacity) {
    char path[192];
    metadataPath(path, sizeof(path), name);
    value[0] = 0;
    FILE *f = fopen(path, "r");
    if (!f)
        return false;
    bool ok = fgets(value, capacity, f) != nullptr;
    fclose(f);
    value[strcspn(value, "\r\n")] = 0;
    return ok;
}
unsigned permissionText(const char *name) {
    static const struct {
        const char *name;
        unsigned text;
    } known[] = {
        {"background", T_PERM_BACKGROUND},
        {"network", T_PERM_NETWORK},
        {"system-files", T_PERM_SYSTEM_FILES},
        {"vehicle-bus", T_PERM_VEHICLE_BUS},
        {"wifi", T_PERM_WIFI},
    };
    for (const auto &entry : known)
        if (!strcmp(entry.name, name))
            return entry.text;
    return T_PERM_OTHER;
}
// Shows what the offered package declares, or returns false when there is nothing to review:
// an install without permissions, or an update that adds none.
bool openReview(int action) {
    char list[160], digest[72];
    if (selected->upstream || !readLine("digest", digest, sizeof(digest)) || !*digest ||
        !readLine(action == 902 ? "NEW_PERMISSIONS" : "PERMISSIONS", list, sizeof(list)) || !*list)
        return false;
    snprintf(reviewDigest, sizeof(reviewDigest), "%s", digest);
    reviewAction = action;
    fprintf(stderr, "EntryStore %s review=%s\n", selected->name, list);
    // The state title says Permissions; the app's name is the first row.
    text(930, selected->name);
    textId(931, action == 902 ? T_REVIEW_UPDATE : T_REVIEW_INSTALL);
    textId(937, action == 902 ? 919 : 918);  // Update, Install (build_image.py)
    unsigned rows = 0;
    char *rest = list;
    for (char *name; (name = strtok_r(rest, ",", &rest)) && rows < 5; ++rows)
        textId(932 + rows, permissionText(name));
    if (!rows) {
        reviewAction = 0;
        return false;
    }
    // The layout has one review state per row count; the second event focuses its Cancel button.
    instance->triggerEvent(3110 + rows);
    instance->triggerEvent(3120 + rows);
    return true;
}
void openNotes() {
    char path[192];
    metadataPath(path, sizeof(path), "NOTES");
    showReleaseNotes(instance, offered, path, true);
}
// Entering a state again restores what it showed when the driver left it. Draw after the change, and
// send everything again once the HMI settled, so the controls match the current state.
evo::app::AppRunnable settle;
bool settling;
void settled(void *) {
    settling = false;
    forgetShown();
    redraw();
}
// focusMain: opened from a menu. The HMI would return to the control used last, which may be Delete.
// Returning from a dialog keeps the focus on the control that opened it.
void enterAppScreen(bool focusMain) {
    instance->triggerEvent(6900);
    const bool changed = redraw();
    const bool installable = !*installed && !external && *offered;
    if (focusMain) instance->triggerEvent(updateOffered() ? 6903 : installable ? 6902 : 6904);
    // Only a content change can leave stale controls after the HMI restores the screen.
    if (changed && !settling) {
        settling = true;
        evo::app::postRunnable(instance, settle, 600);
    }
}
bool run(int action, const char *digest);
void open(const App *app) {
    selected = app;
    reviewAction = 0;
    status = child && !strcmp(selected->id, runningId) ? T_STATUS_WORKING : 0;
    enterAppScreen(true);
    fprintf(stderr, "EntryStore %s action=0\n", selected->name);
    // Not installed and no release known yet, for example right after adding it from the catalog:
    // look for one at once, so Install appears without a separate Check for updates.
    if (!child && !*installed && !external && !*offered) {
        showAfterCheck = false;
        run(904, nullptr);
    }
}
template <unsigned index> bool openApp(void *, const bmw::Parcel &) {
    open(&catalog[index]);
    return true;
}
void finished(void *) {
    int wstatus = 0;
    pid_t pid = waitpid(child, &wstatus, WNOHANG);
    if (!pid || (pid < 0 && errno == EINTR)) {
        evo::app::postRunnable(instance, poll, 400);
        return;
    }
    child = 0;
    int code = pid > 0 && WIFEXITED(wstatus) ? WEXITSTATUS(wstatus) : 1;
    fprintf(stderr, "EntryStore %s operation=%s result=%d\n", runningName, operation, code);
    if (strcmp(runningId, selected->id))
        return;
    if (!strcmp(operation, "description") && (code == 0 || code == 4)) {
        status = 0;
        redraw();
        char path[192];
        metadataPath(path, sizeof(path), "DESCRIPTION");
        showAppDescription(instance, selected->id, selected->name, code == 0 ? path : nullptr);
        return;
    }
    unsigned message = T_STATUS_FAILED;
    if (!strcmp(operation, "rollback")) {
        message = code == 0 ? T_STATUS_RESTORED :
                  code == 3 ? T_STATUS_MANAGED_ELSEWHERE :
                  code == 4 ? T_STATUS_NO_PREVIOUS : T_STATUS_ROLLBACK_FAILED;
    } else if (code == 0) {
        // After a check the state row reports what the Store found.
        if (!strcmp(operation, "check"))
            message = external ? T_STATUS_MANAGED_ELSEWHERE : 0;
        else if (!strcmp(operation, "delete"))
            message = T_STATUS_REMOVED;
        else if (!strcmp(operation, "purge"))
            message = T_STATUS_DATA_DELETED;
        else
            message = T_STATUS_INSTALLED;
    } else if (code == 2)
        message = T_STATUS_UP_TO_DATE;
    else if (code == 3)
        message = T_STATUS_CHECK_AGAIN;
    else if (code == 4)
        message = T_STATUS_DOWNLOAD_FAILED;
    else if (code == 5)
        message = !strcmp(operation, "description") ? T_STATUS_DESCRIPTION_INVALID : T_STATUS_RELEASE_INVALID;
    else if (code == 6)
        message = T_STATUS_INSTALLER_REFUSED;
    else if (code == 7)
        message = T_STATUS_MANAGED_ELSEWHERE;
    else if (code == 10)
        message = T_STATUS_STORE_UPDATE_REQUIRED;
    else if (code == 11)
        message = T_STATUS_WITHDRAWN;
    else if (code == 12)
        message = T_STATUS_WITHDRAWN_RESTORE;
    else if (code == 13)
        message = T_STATUS_KEY_REVOKED;
    else if (code == 14)
        message = T_STATUS_CATALOG_STALE;
    status = message;
    redraw();
    if (showAfterCheck && (code == 0 || code == 2))
        openNotes();
}
bool run(int action, const char *digest);
template <int action> bool manage(void *, const bmw::Parcel &) {
    if (child)
        return true;
    showAfterCheck = action == 904;
    if (showAfterCheck && *offered) {
        openNotes();
        return true;
    }
    const char *directory = appToolDirectory();
    if (action == 906 && selected != &userApp && directory) {
        char path[256];
        snprintf(path, sizeof(path), "%s/description-%s.txt", directory, selected->id);
        if (access(path, R_OK) == 0 || selected == catalog) {
            showAppDescription(instance, selected->id, selected->name, path);
            return true;
        }
    }
    if (action == 907 && selected->upstream) {
        status = T_STATUS_NO_APP_DATA;
        redraw();
        return true;
    }
    if ((action == 901 || action == 902) && *offered && openReview(action))
        return true;
    return run(action, nullptr);
}
bool run(int action, const char *digest) {
    const char *directory = appToolDirectory();
    operation = action == 906 ? "description" : action == 907 ? "purge" : action == 901 ? "install" :
                action == 902 ? "update" : action == 903 ? "delete" : "check";
    const bool needsOffer = action == 901 || action == 902;
    if (needsOffer && !*offered) {
        status = T_STATUS_CHECK_FIRST;
        redraw();
        return true;
    }
    char path[192];
    snprintf(path, sizeof(path), "%s/%s", directory ? directory : "",
             selected->upstream ? "aa-upstream" : selected == &userApp ? "store-native-user" : "store-native");
    const char *args[] = {path, operation, nullptr, nullptr, nullptr, nullptr, nullptr};
    size_t i = 2;
    if (!selected->upstream) {
        args[i++] = selected->id;
        args[i++] = selected->repository;
    }
    if (needsOffer) {
        args[i++] = offered;
        if (digest && !selected->upstream)
            args[i] = digest;
    }
    pid_t pid;
    if (!directory || posix_spawn(&pid, path, nullptr, nullptr, const_cast<char **>(args), environ)) {
        status = T_STATUS_CANNOT_START;
    } else {
        child = pid;
        snprintf(runningId, sizeof(runningId), "%s", selected->id);
        snprintf(runningName, sizeof(runningName), "%s", selected->name);
        status = T_STATUS_WORKING;
        evo::app::postRunnable(instance, poll, 400);
    }
    redraw();
    return true;
}
bool confirmReview(void *, const bmw::Parcel &) {
    if (child || !reviewAction)
        return true;
    const int action = reviewAction;
    reviewAction = 0;
    enterAppScreen(false);
    char digest[72];
    // A check after the review replaced the offer: the driver has not seen its permissions.
    if (!readLine("digest", digest, sizeof(digest)) || strcmp(digest, reviewDigest)) {
        status = T_STATUS_CHECK_AGAIN;
        redraw();
        return true;
    }
    return run(action, reviewDigest);
}
bool cancelReview(void *, const bmw::Parcel &) {
    reviewAction = 0;
    fprintf(stderr, "EntryStore %s review=cancel\n", selected->name);
    status = T_STATUS_CANCELED;
    enterAppScreen(false);
    return true;
}
bool rollback(void *, const bmw::Parcel &) {
    if (child)
        return true;
    if (!*previous) {
        status = T_STATUS_NO_PREVIOUS;
        redraw();
        return true;
    }
    // The installer swaps the kept slot back with its own ownership and lock checks.
    const char *directory = appToolDirectory();
    char path[192];
    snprintf(path, sizeof(path), "%s/store-install", directory ? directory : "");
    const char *args[] = {path, "rollback", selected->id, selected->repository, nullptr};
    pid_t pid;
    if (!directory || posix_spawn(&pid, path, nullptr, nullptr, const_cast<char **>(args), environ)) {
        status = T_STATUS_CANNOT_START;
    } else {
        child = pid;
        operation = "rollback";
        snprintf(runningId, sizeof(runningId), "%s", selected->id);
        snprintf(runningName, sizeof(runningName), "%s", selected->name);
        status = T_STATUS_WORKING;
        evo::app::postRunnable(instance, poll, 400);
    }
    redraw();
    return true;
}
} // namespace

bool canRestartAndroidAuto() {
    char active[64];
    slotLink(active, sizeof(active), "active");
    return selected == catalog && !child && *active;
}

void androidAutoRestartStatus(bool success) {
    if (selected != catalog) return;
    status = success ? T_STATUS_RESTART_REQUESTED : T_STATUS_RESTART_FAILED;
    redraw();
}

void updateText(bmw::PluginApp *app, unsigned model, const char *utf8) {
    // Names and versions come from publishers as UTF-8; the HMI takes UTF-16.
    unsigned short value[160] = {};
    size_t n = 0;
    const unsigned char *p = reinterpret_cast<const unsigned char *>(utf8);
    while (*p && n + 2 < sizeof(value) / sizeof(*value)) {
        unsigned c = *p++;
        if (c >= 128) {
            const unsigned bytes = c < 224 ? 1 : c < 240 ? 2 : 3;
            unsigned v = c & (bytes == 1 ? 31 : bytes == 2 ? 15 : 7), i = 0;
            for (; i < bytes && (*p & 192) == 128; ++i)
                v = (v << 6) | (*p++ & 63);
            const bool shortest = bytes == 1 ? v >= 0x80 : bytes == 2 ? v >= 0x800 : v >= 0x10000;
            c = i == bytes && c >= 194 && c < 245 && shortest && v <= 0x10ffff && !(v >= 0xd800 && v <= 0xdfff)
                    ? v : 0xfffd;
        }
        if (c >= 0x10000) {
            c -= 0x10000;
            value[n++] = 0xd800 + (c >> 10);
            c = 0xdc00 + (c & 1023);
        }
        value[n++] = c < 32 ? 0xfffd : c;
    }
    app->updateModel(model, bmw::BasicString<unsigned short>(value));
}

void returnToAppScreen() {
    enterAppScreen(false);
}

void openRepositoryApp(const char *id, const char *name, const char *repository) {
    snprintf(userId, sizeof(userId), "%s", id);
    snprintf(userName, sizeof(userName), "%s", name);
    snprintf(userRepository, sizeof(userRepository), "%s", repository);
    open(&userApp);
}
void registerAndroidAuto(bmw::PluginApp *app) {
    using evo::app::addAction;
    instance = app;
    registerRepositories(app);
    evo::app::makeRunnable(poll, finished);
    evo::app::makeRunnable(settle, settled);
    addAction(app, 900, openApp<0>);
#include "app_open.inc"
    addAction(app, 901, manage<901>);
    addAction(app, 902, manage<902>);
    addAction(app, 903, manage<903>);
    addAction(app, 904, manage<904>);
    addAction(app, 905, manage<905>);
    addAction(app, 906, manage<906>);
    addAction(app, 907, manage<907>);
    addAction(app, 908, rollback);
    addAction(app, 909, confirmReview);
    addAction(app, 915, cancelReview);
}
