#include "bmw_framework.hpp"
#include "release_notes.hpp"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
const char *appToolDirectory();

namespace {
bmw::PluginApp *instance;
evo::app::AppRunnable poll;
pid_t worker;
bool staging, openAfterCheck, restarting, restartQueued;
enum class Change { None, Stage, Restart };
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

void redraw() {
    instance->updateModel(941, bmw::TextID(updateReady() ? 3740 : 931));
    showVersion(943, "Store ", "/opt/entry-store/current/VERSION");
    showVersion(944, "Release ", "/run/entry-store-available");
    instance->updateModel(945, bmw::TextID(lastMessage));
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
    if (restarting) {
        restarting = false;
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

template <int action> bool handle(void *, const bmw::Parcel &) {
    if (action == 950 || action == 3746) {
        requested = Change::None;
        instance->triggerEvent(6950);
        redraw();
        return true;
    }
    if (action == 953 && !worker && access("/run/entry-store-available", R_OK) == 0) {
        openNotes();
        return true;
    }
    if (worker || restartQueued) return true;
    if (action == 951) {
        const bool restart = updateReady();
        requested = restart ? Change::Restart : Change::Stage;
        instance->updateModel(3740, bmw::TextID(restart ? 3740 : 931));
        instance->updateModel(3762, bmw::TextID(restart ? 3762 : 3763));
        instance->updateModel(3743, bmw::TextID(restart ? 3743 : 3764));
        instance->triggerEvent(3754);
        instance->triggerEvent(3755);
        return true;
    }
    if (action == 3747) {
        const Change choice = requested;
        requested = Change::None;
        instance->triggerEvent(6950);
        if (choice == Change::None || (choice == Change::Restart) != updateReady()) {
            redraw();
            return true;
        }
        if (choice == Change::Restart) {
            char path[] = "/bin/systemctl", option[] = "--no-block", reboot[] = "reboot";
            char *args[] = {path, option, reboot, nullptr};
            pid_t pid;
            if (posix_spawn(&pid, path, nullptr, nullptr, args, environ)) {
                lastMessage = 3745;
            } else {
                worker = pid;
                restarting = true;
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
    evo::app::addAction(app, 950, handle<950>);
    evo::app::addAction(app, 951, handle<951>);
    evo::app::addAction(app, 952, handle<952>);
    evo::app::addAction(app, 953, handle<953>);
    evo::app::addAction(app, 3746, handle<3746>);
    evo::app::addAction(app, 3747, handle<3747>);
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
            break;
        }
    }
    fclose(maps);
}
