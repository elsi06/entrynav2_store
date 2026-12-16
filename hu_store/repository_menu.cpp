#include "bmw_framework.hpp"
#include "aa_menu.hpp"
#include "store_texts.h"
#include <cctype>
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

using namespace storetext;
void text(unsigned model, const char *value) {
    updateText(instance, model, value);
}
// Fixed messages go to textIdModel rows, which the HMI shows in the iDrive language.
void textId(unsigned model, unsigned id) {
    instance->updateModel(model, bmw::TextID(id));
}
const unsigned Empty = 938;  // empty text (store_update_layout.py)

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

void listing(unsigned message = 0) {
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
    textId(1110, message ? message : found ? T_REPOS_SELECT : T_REPOS_NONE);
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
void catalogListing(unsigned message = 0) {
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
    textId(1140, message ? message : !f ? T_CATALOG_NONE : found ? T_CATALOG_SELECT : T_CATALOG_EMPTY);
    for (unsigned i = 0; i < pageSize; ++i) {
        char label[64] = {};
        if (catalogRows[i].id[0])
            snprintf(label, sizeof(label), "%s%s", catalogRows[i].name, added(catalogRows[i]) ? " \xe2\x9c\x93" : "");
        text(1141 + i, label);
        show(CatalogRows + i, catalogRows[i].id[0]);
    }
    show(CatalogNext, found > pageSize);
}

void editor(unsigned message = 0) {
    // Keep the end of a long owner/repository visible.
    size_t len = strlen(input);
    char tail[32];
    snprintf(tail, sizeof(tail), "...%s", len > 24 ? input + len - 24 : input);
    textId(1112, message ? message : T_REPO_ENTER);
    text(1111, len > 24 ? tail : input);
}

// The iDrive speller (repository_layout.py) preloads its text from this model.
const unsigned SpellerResult = 1150, SpellerEvent = 9005;
void openSpeller() {
    text(SpellerResult, input);
    instance->triggerEvent(SpellerEvent);
}

// Accepts "owner/repository" and the forms a driver may type with the URL speller:
// "github.com/owner/repository", "https://github.com/owner/repository/" and a ".git" suffix.
// store-sources checks the result again before it contacts GitHub.
bool takeRepository(const bmw::Parcel &value) {
    const unsigned short empty[] = {0};
    bmw::BasicString<unsigned short> typed(empty);
    value.readWString(typed);
    char text[sizeof(input)] = {};
    size_t n = 0;
    const unsigned short *p = typed.raw();
    for (; p && *p; ++p) {
        if (n + 1 >= sizeof(text))
            return false;
        unsigned c = *p;
        if (c == ' ')
            continue;
        if (!(c < 128 && (isalnum(c) || c == '/' || c == '.' || c == '-' || c == '_' || c == ':')))
            return false;
        text[n++] = static_cast<char>(c);
    }
    const char *start = text;
    static const char *const prefixes[] = {"https://", "http://", "www.github.com/", "github.com/"};
    for (const char *prefix : prefixes)
        if (!strncasecmp(start, prefix, strlen(prefix)))
            start += strlen(prefix);
    size_t len = strlen(start);
    while (len && start[len - 1] == '/')
        --len;
    if (len > 4 && !strncasecmp(start + len - 4, ".git", 4))
        len -= 4;
    memmove(input, start, len);
    input[len] = 0;
    const char *slash = strchr(input, '/');
    return slash && slash != input && slash[1] && !strchr(slash + 1, '/') && !strchr(input, ':');
}

unsigned failure(int code) {
    switch (code) {
    case 4: return T_STATUS_DOWNLOAD_FAILED;
    case 5: return T_REPO_INVALID;
    case 6: return T_REPO_STORAGE;
    case 7: return T_REPO_REGISTERED;
    case 8: return T_CATALOG_NEWER;
    case 9: return T_CATALOG_KEY_DIFFERS;
    case 10: return T_STATUS_KEY_REVOKED;
    case 11: return T_STATUS_CATALOG_STALE;
    default: return T_REPO_FAILED;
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
        catalogListing(code ? (code == 4 ? T_CATALOG_DOWNLOAD_FAILED :
                               code == 5 ? T_CATALOG_INVALID : failure(code)) : 0);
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
        textId(1137, Empty);
        reviewed = false;
        for (unsigned i = 0; i < 4; ++i) {
            char part[17];
            snprintf(part, sizeof(part), "%.16s", fingerprint + 16 * i);
            text(1133 + i, part);
        }

    } else if (code) {
        previewReady = false;
        textId(1137, failure(code));
    } else {
        previewReady = false;
        page = 0;
        enter(9000);
        listing(T_REPO_ADDED);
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
            catalogListing(start("catalog-refresh", nullptr) ? T_CATALOG_REFRESHING : T_CATALOG_REFRESH_FAILED);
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
                catalogListing(T_CATALOG_ID_TAKEN);
        } else {
            previewReady = false;
            snprintf(adding, sizeof(adding), "%s", entry.id);
            catalogListing(start("catalog-add", adding) ? T_CATALOG_ADDING : T_STATUS_CANNOT_START);
            fprintf(stderr, "EntryStore catalog add=%s\n", entry.id);
        }
    } else if (id == 5100 || id == 5105) {
        previewReady = false;
        page = 0;
        enter(9000);
        listing();
        fprintf(stderr, "EntryStore repositories opened\n");
    } else if (id == 5101) {
        // Add repository opens the speller at once; OK looks the repository up.
        input[0] = 0;
        previewReady = false;
        editor();
        openSpeller();
        fprintf(stderr, "EntryStore repository speller opened\n");
    } else if (id == 5103) {
        previewReady = false;
        openSpeller();
        fprintf(stderr, "EntryStore repository speller opened\n");
    } else if (id == 5102) {
        previewReady = false;
        if (!input[0])
            openSpeller();
        else
            editor(start("discover") ? T_REPO_LOOKING_UP : T_REPO_LOOKUP_FAILED);
    } else if ((id == 5106 || id == 5107) && previewReady) {
        reviewed = id == 5106;
        instance->triggerEvent(reviewed ? 9003 : 9002);
    } else if (id == 5104 && previewReady && reviewed) {
        textId(1137, start("trust") ? T_REPO_SAVING : T_REPO_SAVE_FAILED);
    } else if (id == 5114) {
        page = more ? page + 1 : 0;
        listing();
    } else if (id >= 5110 && id < 5110 + pageSize) {
        const Source &entry = rows[id - 5110];
        if (entry.id[0])
            openRepositoryApp(entry.id, entry.name, entry.repo);
    }
    return true;
}

// The speller's OK: show what was entered and look it up right away.
bool spellerResult(void *, const bmw::Parcel &value) {
    if (child)
        return true;
    previewReady = false;
    const bool valid = takeRepository(value);
    fprintf(stderr, "EntryStore repository input=%s valid=%d\n", input, valid);
    instance->triggerEvent(9001);
    if (!valid)
        editor(T_REPO_FORMAT);
    else
        editor(start("discover") ? T_REPO_LOOKING_UP : T_REPO_LOOKUP_FAILED);
    return true;
}

// Sent while the driver types; the result action carries the complete text.
bool spellerInput(void *, const bmw::Parcel &) {
    return true;
}
} // namespace

void registerRepositories(bmw::PluginApp *app) {
    using evo::app::addAction;
    instance = app;
    evo::app::makeRunnable(poll, finished);
    evo::app::makeRunnable(settle, settled);
    // repository_layout.py declares these speller actions; they read the speller's text.
    addAction(app, 5130, spellerResult);
    addAction(app, 5131, spellerInput);
#include "repository_actions.inc"
}
