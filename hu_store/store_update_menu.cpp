#include "bmw_framework.hpp"
#include "aa_menu.hpp"
#include "release_notes.hpp"
#include "version_order.h"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
const char *appToolDirectory();

namespace {
bmw::PluginApp *instance;
evo::app::AppRunnable poll;
pid_t worker;
bool staging, openAfterCheck, restartQueued;
enum class Change { None, Stage, Restart, RestartApp };
Change restarting = Change::None;
Change requested = Change::None;
void openNotes();
int lastMessage = 938;

void showVersion(unsigned id, const char *prefix, const char *path) {
    char version[40] = {};
    FILE *file = fopen(path, "r");
    if (file) {
        if (!fgets(version, sizeof(version), file)) version[0] = 0;
        fclose(file);
    }
    version[strcspn(version, "\r\n")] = 0;
    char label[80] = {};
    if (*version) snprintf(label, sizeof(label), "%s%s", prefix, version);
    unsigned short text[80] = {};
    for (size_t i = 0; label[i]; ++i) text[i] = static_cast<unsigned char>(label[i]);
    instance->updateModel(id, bmw::BasicString<unsigned short>(text));
    if (id == 943) fprintf(stderr, "EntryStore settings version=%s\n", version);
}

bool updateReady() {
    const char *root = "/opt/entry-store";
    char slot[128] = {};
    if (readlink("/opt/entry-store/current", slot, sizeof(slot)-1) < 0) return false;
    if (!strcmp(slot, "/var/local/data/entry-store/updater/current")) {
        root = "/var/local/data/entry-store/updater";
        memset(slot, 0, sizeof(slot));
        if (readlink("/var/local/data/entry-store/updater/current", slot, sizeof(slot)-1) < 0) return false;
    }
    char path[128], pair[8] = {};
    snprintf(path, sizeof(path), "%s/trial", root);
    if (access(path, F_OK) == 0) return false;
    snprintf(path, sizeof(path), "%s/pending", root);
    FILE *f = fopen(path, "r");
    if (!f) return false;
    bool ok = fgets(pair, sizeof(pair), f) && fgetc(f) == EOF &&
              ((!strcmp(slot, "slots/A") && !strcmp(pair, "A B\n")) ||
               (!strcmp(slot, "slots/B") && !strcmp(pair, "B A\n")));
    fclose(f);
    return ok;
}

void readVersion(const char *path, char (&version)[40]) {
    version[0] = 0;
    FILE *file = fopen(path, "r");
    if (!file) return;
    if (!fgets(version, sizeof(version), file)) version[0] = 0;
    fclose(file);
    version[strcspn(version, "\r\n")] = 0;
}

bool updateOffered() {
    char current[40], available[40];
    readVersion("/opt/entry-store/current/VERSION", current);
    readVersion("/run/entry-store-available", available);
    return updateReady() || (*current && *available && version_compare(available, current) > 0);
}

// Store settings components, in their order on screen (store_update_layout.py).
enum : unsigned { ReleaseLabel = 2942, MessageLabel = 2943, UpdateButton = 2944, CheckButton = 2945, NotesButton = 2946 };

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

// What the settings screen shows, to tell whether a return to it can show stale controls.
char drawn[160];

// Returns true when the screen content changed since the last draw.
bool redraw() {
    const bool ready = updateReady(), offered = updateOffered();
    char current[40], available[40];
    readVersion("/opt/entry-store/current/VERSION", current);
    readVersion("/run/entry-store-available", available);
    instance->updateModel(941, bmw::TextID(ready ? 3740 : 931));
    showVersion(943, "Store ", "/opt/entry-store/current/VERSION");
    showVersion(944, "Release ", "/run/entry-store-available");
    instance->updateModel(945, bmw::TextID(lastMessage));
    // Update store appears once a check found a newer release, Restart iDrive once it is staged.
    show(UpdateButton, offered);
    show(CheckButton, true);
    show(NotesButton, *available);
    // No gaps for a release or a message the menu does not have yet.
    show(ReleaseLabel, *available);
    show(MessageLabel, lastMessage != 938);
    char now[sizeof(drawn)];
    snprintf(now, sizeof(now), "%d|%d|%s|%s|%d", ready, offered, current, available, lastMessage);
    const bool changed = strcmp(now, drawn) != 0;
    memcpy(drawn, now, sizeof(drawn));
    return changed;
}

void finished(void *) {
    int status = 0;
    pid_t result = waitpid(worker, &status, WNOHANG);
    if (!result || (result < 0 && errno == EINTR)) {
        evo::app::postRunnable(instance, poll, 400);
        return;
    }
    int code = result > 0 && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    worker = 0;
    if (restarting != Change::None) {
        if (restarting == Change::RestartApp) androidAutoRestartStatus(code == 0);
        restarting = Change::None;
        restartQueued = code == 0;
        lastMessage = restartQueued ? 3744 : 3745;
        redraw();
        return;
    }
    lastMessage = code == 0 ? (staging ? 934 : 937) : code == 2 ? 935 : 936;
    fprintf(stderr, "EntryStore %s result=%d\n", staging ? "update" : "check", code);
    redraw();
    if (openAfterCheck && (code == 0 || code == 2)) openNotes();
    openAfterCheck = false;
}

void openNotes() {
    char version[40] = {};
    FILE *available = fopen("/run/entry-store-available", "r");
    if (available) {
        if (!fgets(version, sizeof(version), available)) version[0] = 0;
        fclose(available);
    }
    version[strcspn(version, "\r\n")] = 0;
    showReleaseNotes(instance, version, "/run/entry-store-notes", true);
}

bool confirmationFocus(void *, const bmw::Parcel &value) {
    if (!evo::app::parcelBool(value)) requested = Change::None;
    return true;
}

evo::app::AppRunnable settle;
bool settling;
void settled(void *) {
    settling = false;
    forgetShown();
    redraw();
}
// Entering a state again restores what it showed when the driver left it. Draw after the change,
// and send everything again once the HMI settled if the content changed meanwhile.
// focusMain: opened from the Apps menu. Returning from the confirmation keeps the HMI's focus on the
// control that opened it; an extra focus event there would delay the driver's next action.
void enterSettings(bool focusMain) {
    instance->triggerEvent(6950);
    const bool changed = redraw();
    if (focusMain) instance->triggerEvent(updateOffered() ? 6951 : 6952);
    // The HMI restores what the screen showed when the driver left it. That is only stale when the
    // content changed meanwhile; a settle pass otherwise slows the next action for nothing.
    if (changed && !settling) {
        settling = true;
        evo::app::postRunnable(instance, settle, 600);
    }
}

template <int action> bool handle(void *, const bmw::Parcel &) {
    if (action == 950 || action == 3746) {
        const bool returnToApp = action == 3746 && requested == Change::RestartApp;
        requested = Change::None;
        if (returnToApp) returnToAppScreen();
        else enterSettings(action == 950);
        return true;
    }
    if (action == 953 && !worker && access("/run/entry-store-available", R_OK) == 0) {
        openNotes();
        return true;
    }
    if (worker || restartQueued) return true;
    if (action == 951 || action == 3772) {
        const bool appRestart = action == 3772;
        if (appRestart && !canRestartAndroidAuto()) return true;
        const bool pending = updateReady();
        const bool restart = appRestart || pending;
        requested = appRestart ? Change::RestartApp : restart ? Change::Restart : Change::Stage;
        instance->updateModel(3740, bmw::TextID(appRestart ? 3770 : restart ? 3740 : 931));
        instance->updateModel(3760, bmw::TextID(appRestart && !pending ? 3771 : 3760));
        instance->updateModel(3761, bmw::TextID(appRestart && !pending ? 3763 : 3761));
        instance->updateModel(3762, bmw::TextID(restart ? 3762 : 3763));
        instance->updateModel(3743, bmw::TextID(restart ? 3743 : 3764));
        instance->triggerEvent(3754);
        instance->triggerEvent(3755);
        return true;
    }
    if (action == 3747) {
        const Change choice = requested;
        requested = Change::None;
        const bool appRestart = choice == Change::RestartApp;
        if (appRestart) returnToAppScreen();
        else enterSettings(false);
        // Nothing to do, or the update state changed under the prompt: the screen is drawn already.
        if (choice == Change::None || (appRestart ? !canRestartAndroidAuto() :
                                        (choice == Change::Restart) != updateReady()))
            return true;
        if (appRestart || choice == Change::Restart) {
            // Android Auto also restarts the whole head unit: restarting only the HMI service while
            // Android Auto runs can leave the display black.
            char path[] = "/bin/systemctl", option[] = "--no-block", reboot[] = "reboot";
            char *args[] = {path, option, reboot, nullptr};
            pid_t pid;
            int error = posix_spawn(&pid, args[0], nullptr, nullptr, args, environ);
            if (appRestart) androidAutoRestartStatus(error == 0);
            if (error) {
                lastMessage = 3745;
            } else {
                worker = pid;
                restarting = choice;
                lastMessage = 3744;
                evo::app::postRunnable(instance, poll, 400);
            }
            redraw();
            return true;
        }
    }
    staging = action == 3747;
    openAfterCheck = action == 953;
    const char *directory = appToolDirectory();
    if (!directory) { lastMessage = 936; redraw(); return true; }
    char path[256];
    snprintf(path, sizeof(path), "%s/access.sh", directory);
    char *args[] = {const_cast<char *>(path), const_cast<char *>(staging ? "stage" : "check"), nullptr};
    pid_t pid;
    if (posix_spawn(&pid, path, nullptr, nullptr, args, environ)) {
        lastMessage = 936;
    } else {
        worker = pid;
        lastMessage = 933;
        fprintf(stderr, "EntryStore %s requested\n", staging ? "update" : "check");
        evo::app::postRunnable(instance, poll, 400);
    }
    redraw();
    return true;
}
}

void registerStoreUpdate(bmw::PluginApp *app) {
    instance = app;
    registerReleaseNotes(app);
    evo::app::addStateHandler(app, 3750, 1, confirmationFocus);
    evo::app::makeRunnable(poll, finished);
    evo::app::makeRunnable(settle, settled);
    evo::app::addAction(app, 950, handle<950>);
    evo::app::addAction(app, 951, handle<951>);
    evo::app::addAction(app, 952, handle<952>);
    evo::app::addAction(app, 953, handle<953>);
    evo::app::addAction(app, 3772, handle<3772>);
    evo::app::addAction(app, 3746, handle<3746>);
    evo::app::addAction(app, 3747, handle<3747>);
}

namespace {
// The slot whose libMiniExtensions.so this process mapped, or 0.
char loadedSlot() {
    FILE *maps = fopen("/proc/self/maps", "r");
    if (!maps) return 0;
    char line[512], slot = 0;
    const char *prefix = " /opt/entry-store/slots/";
    while (!slot && fgets(line, sizeof(line), maps)) {
        const char *at = strstr(line, prefix);
        if (!at) continue;
        at += strlen(prefix);
        if ((at[0] == 'A' || at[0] == 'B') && !strcmp(at + 1, "/libMiniExtensions.so\n")) slot = at[0];
    }
    fclose(maps);
    return slot;
}
}  // namespace

void storeLog(const char *event) {
    // Only on the vehicle layout: its updater directory is on the data partition.
    const char *directory = "/var/local/data/entry-store/updater";
    if (access(directory, W_OK) != 0) return;
    char slot = loadedSlot(), version[24] = "?";
    if (slot) {
        char path[64];
        snprintf(path, sizeof(path), "/opt/entry-store/slots/%c/VERSION", slot);
        if (FILE *file = fopen(path, "r")) {
            if (!fgets(version, sizeof(version), file)) strcpy(version, "?");
            fclose(file);
        }
        version[strcspn(version, "\r\n")] = 0;
    }
    char stamp[32] = "?";
    time_t now = time(nullptr);
    struct tm local;
    if (localtime_r(&now, &local)) strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &local);
    int fd = open("/var/local/data/entry-store/updater/store.log", O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (fd < 0) return;
    char line[160];
    int length = snprintf(line, sizeof(line), "%s plugin %s, slot %c version %s\n", stamp, event, slot ? slot : '?', version);
    if (length > 0) {
        ssize_t written = write(fd, line, static_cast<size_t>(length) < sizeof(line) ? length : sizeof(line) - 1);
        (void)written;
    }
    close(fd);
}

// Called only when the driver opens Apps, after the OEM integrated the plugin.
void confirmStoreTrial() {
    const char *trial = "/var/local/data/entry-store/updater/trial";
    FILE *record = fopen(trial, "r");
    if (!record) return;
    char pair[8] = {};
    bool valid = fgets(pair, sizeof(pair), record) && (!strcmp(pair, "A B\n") || !strcmp(pair, "B A\n"));
    fclose(record);
    if (!valid) return;
    char expected[128];
    snprintf(expected, sizeof(expected), " /opt/entry-store/slots/%c/libMiniExtensions.so\n", pair[2]);
    FILE *maps = fopen("/proc/self/maps", "r");
    if (!maps) return;
    char line[512];
    while (fgets(line, sizeof(line), maps)) {
        if (strstr(line, expected)) {
            unlink(trial);
            fclose(maps);
            sync();
            storeLog("confirmed the trial, Apps opened");
            return;
        }
    }
    fclose(maps);
    storeLog("Apps opened, but the trial's slot is not loaded");
}
