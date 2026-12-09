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
char status[96], offered[64];

void text(unsigned id, const char *s) {
    unsigned short value[160] = {};
    for (size_t i = 0; s[i] && i < 159; ++i)
        value[i] = static_cast<unsigned char>(s[i]);
    instance->updateModel(id, bmw::BasicString<unsigned short>(value));
}
void metadataPath(char *path, size_t capacity, const char *name) {
    if (selected->upstream)
        snprintf(path, capacity, "/run/entry-store-aa/current/%s", name);
    else
        snprintf(path, capacity, "/run/entry-store-app-offers/%s/%s", selected->id, name);
}
void redraw() {
    char path[192], installed[64] = {}, label[160];
    if (selected == catalog)
        snprintf(path, sizeof(path), "/opt/entry-store-aa/active");
    else
        snprintf(path, sizeof(path), "/opt/entry-store-apps/%s/active", selected->id);
    ssize_t n = readlink(path, installed, sizeof(installed) - 1);
    if (n > 0)
        installed[n] = 0;
    metadataPath(path, sizeof(path), "VERSION");
    offered[0] = 0;
    FILE *f = fopen(path, "r");
    if (f) {
        if (fgets(offered, sizeof(offered), f))
            offered[strcspn(offered, "\r\n")] = 0;
        fclose(f);
    }
    text(926, selected->name);
    snprintf(label, sizeof(label), "Installed: %s", *installed ? installed : "none managed");
    text(910, label);
    snprintf(label, sizeof(label), "Available: %s", *offered ? offered : "check for updates");
    text(911, label);
    text(927, status);
}
void openNotes() {
    char path[192];
    metadataPath(path, sizeof(path), "NOTES");
    showReleaseNotes(instance, offered, path, true);
}
void open(const App *app) {
    selected = app;
    snprintf(status, sizeof(status), "%s", child && !strcmp(selected->id, runningId) ? "Working..." : "");
    instance->triggerEvent(6900);
    redraw();
    fprintf(stderr, "EntryStore %s action=0\n", selected->name);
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
        status[0] = 0;
        redraw();
        char path[192];
        metadataPath(path, sizeof(path), "DESCRIPTION");
        showAppDescription(instance, selected->id, selected->name, code == 0 ? path : nullptr);
        return;
    }
    const char *message = "Operation failed";
    if (code == 0) {
        if (!strcmp(operation, "check"))
            message = "Release available";
        else if (!strcmp(operation, "delete"))
            message = "Removed";
        else if (!strcmp(operation, "purge"))
            message = "App data deleted";
        else
            message = "Installed. Restart HMI to load.";
    } else if (code == 2)
        message = "Already up to date";
    else if (code == 3)
        message = "Check for updates again";
    else if (code == 4)
        message = "Download failed. Check Wi-Fi.";
    else if (code == 5)
        message = !strcmp(operation, "description") ? "Description verification failed" : "Release verification failed";
    else if (code == 6)
        message = "Installer refused the change";
    else if (code == 7)
        message = "Managed outside this source";
    else if (code == 10)
        message = "Store update required";
    snprintf(status, sizeof(status), "%s", message);
    redraw();
    if (showAfterCheck && (code == 0 || code == 2))
        openNotes();
}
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
        snprintf(status, sizeof(status), "No Store-managed app data");
        redraw();
        return true;
    }
    operation = action == 906 ? "description" : action == 907 ? "purge" : action == 901 ? "install" :
                action == 902 ? "update" : action == 903 ? "delete" : "check";
    const bool needsOffer = action == 901 || action == 902;
    if (needsOffer && !*offered) {
        snprintf(status, sizeof(status), "Check for updates first");
        redraw();
        return true;
    }
    char path[192];
    snprintf(path, sizeof(path), "%s/%s", directory ? directory : "",
             selected->upstream ? "aa-upstream" : selected == &userApp ? "store-native-user" : "store-native");
    const char *args[] = {path, operation, nullptr, nullptr, nullptr, nullptr};
    size_t i = 2;
    if (!selected->upstream) {
        args[i++] = selected->id;
        args[i++] = selected->repository;
    }
    if (needsOffer)
        args[i] = offered;
    pid_t pid;
    if (!directory || posix_spawn(&pid, path, nullptr, nullptr, const_cast<char **>(args), environ)) {
        snprintf(status, sizeof(status), "Could not start app manager");
    } else {
        child = pid;
        snprintf(runningId, sizeof(runningId), "%s", selected->id);
        snprintf(runningName, sizeof(runningName), "%s", selected->name);
        snprintf(status, sizeof(status), "Working...");
        evo::app::postRunnable(instance, poll, 400);
    }
    redraw();
    return true;
}
} // namespace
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
    addAction(app, 900, openApp<0>);
#include "app_open.inc"
    addAction(app, 901, manage<901>);
    addAction(app, 902, manage<902>);
    addAction(app, 903, manage<903>);
    addAction(app, 904, manage<904>);
    addAction(app, 905, manage<905>);
    addAction(app, 906, manage<906>);
    addAction(app, 907, manage<907>);
}
