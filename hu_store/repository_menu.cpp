#include "bmw_framework.hpp"
#include "aa_menu.hpp"
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <strings.h>
#include <dirent.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
const char *appToolDirectory();

namespace {
const char sourceDir[] = "/var/local/data/entry-store/sources";
const char previewDir[] = "/run/entry-store-source-preview";
const char catalogFile[] = "/var/local/data/entry-store/catalog/store-catalog.txt";
struct Source {
    char id[49], name[41], repo[141];
};
constexpr unsigned pageSize = 4;
Source rows[pageSize], catalogRows[pageSize];
unsigned page, catalogPage;
bool more, catalogMore;
char adding[49];
bmw::PluginApp *instance;
evo::app::AppRunnable poll;
pid_t child;
const char *operation;
char input[141], fingerprint[65];
bool previewReady, reviewed;

// Fixed component IDs from repository_layout.py.
const unsigned RepositoryRows = 10900, RepositoryNext = 10904, CatalogRows = 10910, CatalogNext = 10914;
// Last visibility sent per list control, sent again once a re-entered list settled.
bool shown[2][pageSize + 1];
void show(unsigned component, bool visible) {
    const bool catalogList = component >= CatalogRows;
    shown[catalogList][component - (catalogList ? CatalogRows : RepositoryRows)] = visible;
    instance->setProperty(component, 3, bmw::Parcel(visible));
}
evo::app::AppRunnable settle;
bool settling;
void settled(void *) {
    settling = false;
    for (unsigned i = 0; i <= pageSize; ++i) {
        instance->setProperty(RepositoryRows + i, 3, bmw::Parcel(shown[0][i]));
        instance->setProperty(CatalogRows + i, 3, bmw::Parcel(shown[1][i]));
    }
}
// Entering a state again restores what it showed when the driver left it.
void enter(unsigned event) {
    instance->triggerEvent(event);
    if (!settling) {
        settling = true;
        evo::app::postRunnable(instance, settle, 600);
    }
}

void text(unsigned model, const char *value) {
    unsigned short data[160] = {};
    for (size_t i = 0; i < 159 && value[i]; ++i)
        data[i] = static_cast<unsigned char>(value[i]);
    instance->updateModel(model, bmw::BasicString<unsigned short>(data));
}

template <size_t size>
bool readField(const char *dir, const char *field, char (&out)[size]) {
    char path[256];
    snprintf(path, sizeof(path), "%s/%s", dir, field);
    FILE *f = fopen(path, "r");
    if (!f)
        return false;
    char line[size + 2];
    bool ok = fgets(line, sizeof(line), f) && fgetc(f) == EOF;
    fclose(f);
    if (!ok)
        return false;
    line[strcspn(line, "\r\n")] = 0;
    size_t length = strlen(line);
    if (!length || length >= size)
        return false;
    memcpy(out, line, length + 1);
    return true;
}

void listing(const char *message = nullptr) {
    struct dirent **list = nullptr;
    int count = scandir(sourceDir, &list, nullptr, alphasort);
    unsigned found = 0;
    memset(rows, 0, sizeof(rows));
    for (int i = 0; i < count; ++i) {
        const char *id = list[i]->d_name;
        if (id[0] != '.' && strlen(id) < sizeof(Source::id)) {
            Source entry = {};
            char dir[160];
            snprintf(dir, sizeof(dir), "%s/%s", sourceDir, id);
            if (readField(dir, "NAME", entry.name) && readField(dir, "REPO", entry.repo)) {
                snprintf(entry.id, sizeof(entry.id), "%s", id);
                if (found / pageSize == page)
                    rows[found % pageSize] = entry;
                ++found;
            }
        }
        free(list[i]);
    }
    free(list);
    more = found > (page + 1) * pageSize;
    char status[96];
    snprintf(status, sizeof(status), "Saved repositories: %u", found);
    text(1110, message ? message : status);
    for (unsigned i = 0; i < pageSize; ++i) {
        text(1120 + i, rows[i].id[0] ? rows[i].name : "");
        show(RepositoryRows + i, rows[i].id[0]);
    }
    show(RepositoryNext, found > pageSize);
}

bool added(const Source &entry, Source *saved = nullptr) {
    char dir[160];
    Source local = {};
    snprintf(dir, sizeof(dir), "%s/%s", sourceDir, entry.id);
    if (!readField(dir, "NAME", local.name) || !readField(dir, "REPO", local.repo))
        return false;
    snprintf(local.id, sizeof(local.id), "%s", entry.id);
    if (saved)
        *saved = local;
    return true;
}

// Rows were verified against the Store key when the catalog was saved.
// Enrollment verifies the signed catalog again before it trusts a key.
void catalogListing(const char *message = nullptr) {
    unsigned found = 0;
    memset(catalogRows, 0, sizeof(catalogRows));
    FILE *f = fopen(catalogFile, "r");
    char line[256];
    for (unsigned number = 0; f && fgets(line, sizeof(line), f); ++number) {
        line[strcspn(line, "\r\n")] = 0;
        char id[64], key[80], repo[160];
        int offset = 0;
        if (number < 2 || sscanf(line, "app %63s %79s %159s %n", id, key, repo, &offset) != 3 || !offset ||
            strlen(id) >= sizeof(Source::id) || strlen(repo) >= sizeof(Source::repo) ||
            strlen(line + offset) >= sizeof(Source::name))
            continue;
        if (found / pageSize == catalogPage) {
            Source &entry = catalogRows[found % pageSize];
            snprintf(entry.id, sizeof(entry.id), "%s", id);
            snprintf(entry.repo, sizeof(entry.repo), "%s", repo);
            snprintf(entry.name, sizeof(entry.name), "%s", line + offset);
        }
        ++found;
    }
    if (f)
        fclose(f);
    catalogMore = found > (catalogPage + 1) * pageSize;
    char status[96];
    if (!f)
        snprintf(status, sizeof(status), "No catalog yet. Select Refresh catalog.");
    else if (found > pageSize)
        snprintf(status, sizeof(status), "Apps in catalog: %u (page %u of %u)", found, catalogPage + 1,
                 (found + pageSize - 1) / pageSize);
    else
        snprintf(status, sizeof(status), "Apps in catalog: %u", found);
    text(1140, message ? message : status);
    for (unsigned i = 0; i < pageSize; ++i) {
        char label[64] = {};
        if (catalogRows[i].id[0])
            snprintf(label, sizeof(label), "%s%s", catalogRows[i].name, added(catalogRows[i]) ? " (added)" : "");
        text(1141 + i, label);
        show(CatalogRows + i, catalogRows[i].id[0]);
    }
    show(CatalogNext, found > pageSize);
}

void editor(const char *message = nullptr) {
    // Keep the latest characters visible as the owner/repository grows.
    size_t len = strlen(input);
    char tail[32];
    snprintf(tail, sizeof(tail), "...%s", len > 24 ? input + len - 24 : input);
    text(1111, message ? message : len > 24 ? tail : len ? input : "Enter owner/repository");
}

const char *failure(int code) {
    switch (code) {
    case 4: return "Download failed. Check Wi-Fi.";
    case 5: return "Invalid repository or publisher key";
    case 6: return "Repository storage unavailable";
    case 7: return "App or repository already registered";
    case 8: return "Saved catalog is newer";
    case 9: return "Publisher key differs from catalog";
    default: return "Repository operation failed";
    }
}

void finished(void *) {
    int status = 0;
    pid_t result = waitpid(child, &status, WNOHANG);
    if (!result || (result < 0 && errno == EINTR)) {
        evo::app::postRunnable(instance, poll, 400);
        return;
    }
    child = 0;
    int code = result > 0 && WIFEXITED(status) ? WEXITSTATUS(status) : 1;
    fprintf(stderr, "EntryStore repository operation=%s result=%d\n", operation, code);
    if (!strcmp(operation, "catalog-refresh")) {
        catalogPage = 0;
        catalogListing(code ? (code == 4 ? "Catalog download failed. Check Wi-Fi." :
                               code == 5 ? "Catalog verification failed" : failure(code)) : nullptr);
    } else if (!strcmp(operation, "catalog-add")) {
        Source entry = {}, saved = {};
        snprintf(entry.id, sizeof(entry.id), "%s", adding);
        if (!code && added(entry, &saved))
            openRepositoryApp(saved.id, saved.name, saved.repo);
        else
            catalogListing(failure(code ? code : 6));
    } else if (!strcmp(operation, "discover")) {
        Source preview = {};
        if (code || !readField(previewDir, "NAME", preview.name) ||
            !readField(previewDir, "REPO", preview.repo) ||
            !readField(previewDir, "FINGERPRINT", fingerprint) || strlen(fingerprint) != 64) {
            editor(failure(code ? code : 5));
            return;
        }
        previewReady = true;
        instance->triggerEvent(9002);
        text(1130, preview.name);
        text(1131, preview.repo);
        reviewed = false;
        for (unsigned i = 0; i < 4; ++i) {
            char part[17];
            snprintf(part, sizeof(part), "%.16s", fingerprint + 16 * i);
            text(1133 + i, part);
        }

    } else if (code) {
        previewReady = false;
        text(1131, failure(code));
    } else {
        previewReady = false;
        page = 0;
        enter(9000);
        listing("Repository added");
    }
}

bool start(const char *op, const char *value = input) {
    const char *directory = appToolDirectory();
    if (!directory)
        return false;
    char path[160];
    snprintf(path, sizeof(path), "%s/store-sources", directory);
    const char *args[] = {path, op, value, strcmp(op, "trust") ? nullptr : fingerprint, nullptr};
    pid_t pid;
    if (posix_spawn(&pid, path, nullptr, nullptr, const_cast<char **>(args), environ))
        return false;
    child = pid;
    operation = op;
    evo::app::postRunnable(instance, poll, 400);
    return true;
}

template <unsigned id>
bool action(void *, const bmw::Parcel &) {
    if (child)
        return true;
    if (id == 5120 || id == 5126) {
        previewReady = false;
        catalogPage = 0;
        if (id == 5120)
            enter(9004);
        bool saved = access(catalogFile, R_OK) == 0;
        if (id == 5126 || !saved)
            catalogListing(start("catalog-refresh", nullptr) ? "Refreshing catalog..." : "Could not start refresh");
        else
            catalogListing();
        fprintf(stderr, "EntryStore catalog opened\n");
    } else if (id == 5125) {
        catalogPage = catalogMore ? catalogPage + 1 : 0;
        catalogListing();
    } else if (id >= 5121 && id < 5121 + pageSize) {
        const Source &entry = catalogRows[id - 5121];
        Source saved = {};
        if (!entry.id[0]) {
        } else if (added(entry, &saved)) {
            if (!strcasecmp(saved.repo, entry.repo))
                openRepositoryApp(saved.id, saved.name, saved.repo);
            else
                catalogListing("App ID used by another repository");
        } else {
            previewReady = false;
            snprintf(adding, sizeof(adding), "%s", entry.id);
            char message[96];
            snprintf(message, sizeof(message), "Adding %s...", entry.name);
            catalogListing(start("catalog-add", adding) ? message : "Could not start app manager");
            fprintf(stderr, "EntryStore catalog add=%s\n", entry.id);
        }
    } else if (id == 5100 || id == 5105) {
        previewReady = false;
        page = 0;
        enter(9000);
        listing();
        fprintf(stderr, "EntryStore repositories opened\n");
    } else if (id == 5101) {
        input[0] = 0;
        previewReady = false;
        instance->triggerEvent(9001);
        editor();
    } else if (id == 5102) {
        previewReady = false;
        editor(start("discover") ? "Looking up repository..." : "Could not start lookup");
    } else if ((id == 5106 || id == 5107) && previewReady) {
        reviewed = id == 5106;
        instance->triggerEvent(reviewed ? 9003 : 9002);
    } else if (id == 5104 && previewReady && reviewed) {
        text(1131, start("trust") ? "Saving repository..." : "Could not save repository");
    } else if (id == 5114) {
        page = more ? page + 1 : 0;
        listing();
    } else if (id >= 5110 && id < 5110 + pageSize) {
        const Source &entry = rows[id - 5110];
        if (entry.id[0])
            openRepositoryApp(entry.id, entry.name, entry.repo);
    } else if (id == 5103 || id >= 5200) {
        previewReady = false;
        size_t len = strlen(input);
        if (id == 5103) {
            if (len)
                input[len - 1] = 0;
        } else if (len + 1 < sizeof(input)) {
            input[len] = id - 5200;
            input[len + 1] = 0;
        }
        editor();
        fprintf(stderr, "EntryStore repository input=%s\n", input);
    }
    return true;
}
} // namespace

void registerRepositories(bmw::PluginApp *app) {
    using evo::app::addAction;
    instance = app;
    evo::app::makeRunnable(poll, finished);
    evo::app::makeRunnable(settle, settled);
#include "repository_actions.inc"
}
