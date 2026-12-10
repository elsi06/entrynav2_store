#include "bmw_framework.hpp"
#include "release_notes.hpp"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

namespace {
bmw::PluginApp *instance;
evo::app::AppRunnable poll;
pid_t worker;
bool staging, openAfterCheck;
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

void redraw() {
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

template <int action> bool handle(void *, const bmw::Parcel &) {
    if (action == 950) {
        instance->triggerEvent(6950);
        redraw();
        return true;
    }
    if (action == 953 && !worker && access("/run/entry-store-available", R_OK) == 0) {
        openNotes();
        return true;
    }
    if (worker) return true;
    staging = action == 951;
    openAfterCheck = action == 953;
    const char *path = "/opt/entry-store/store-update.sh";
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
    evo::app::makeRunnable(poll, finished);
    evo::app::addAction(app, 950, handle<950>);
    evo::app::addAction(app, 951, handle<951>);
    evo::app::addAction(app, 952, handle<952>);
    evo::app::addAction(app, 953, handle<953>);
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
    snprintf(expected, sizeof(expected), " /var/local/data/entry-store/updater/slots/%c/libMiniExtensions.so\n", pair[2]);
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
