#include "bmw_framework.hpp"
#include "release_notes.hpp"
#include <cstdio>
#include <cstring>

namespace {
constexpr size_t MaxBytes = 8192;
constexpr size_t Width = 32;
// Text fades at the right edge of the OEM list. Reserve the fade area and
// account for wide capitals and non-Latin glyphs when choosing a word break.
unsigned glyphWidth(unsigned short c) {
    if (c > 255) return 36;
    if (c == ' ' || c == 'i' || c == 'l' || c == '.' || c == ',') return 12;
    if (c == 'M' || c == 'W' || c == 'm' || c == 'w') return 32;
    if (c >= 'A' && c <= 'Z') return 26;
    return 22;
}
constexpr size_t PageSize = 3;
struct Row { size_t start, length; };
unsigned short content[MaxBytes + 1];
Row rows[MaxBytes / 2 + 1];
size_t count, page;
char readerHeading[48];
bool description;

bool decode(const unsigned char *bytes, size_t length) {
    size_t used = 0, i = 0;
    while (i < length) {
        unsigned c = bytes[i++];
        if (c >= 128) {
            unsigned extra = c < 224 ? 1 : c < 240 ? 2 : 3;
            if (c < 194 || c > 244 || length - i < extra) return false;
            c &= extra == 1 ? 31 : extra == 2 ? 15 : 7;
            for (unsigned j = 0; j < extra; ++j) {
                unsigned next = bytes[i++];
                if ((next & 192) != 128) return false;
                c = (c << 6) | (next & 63);
            }
            if ((extra == 2 && c < 2048) || (extra == 3 && c < 65536) ||
                c > 0x10ffff || (c >= 0xd800 && c <= 0xdfff)) return false;
        }
        if (c == '\r') continue;
        if (c == '\t') c = ' ';
        if (c < 32 && c != '\n') return false;
        if (c > 65535) {
            c -= 65536;
            content[used++] = 0xd800 + (c >> 10);
            c = 0xdc00 + (c & 1023);
        }
        content[used++] = c;
    }
    content[used] = 0;
    for (size_t start = 0; start < used;) {
        while (start < used && (content[start] == ' ' || content[start] == '\n')) ++start;
        if (start == used) break;
        size_t end = start, space = start;
        unsigned pixels = 0;
        while (end < used && end - start < Width && pixels + glyphWidth(content[end]) <= 536 && content[end] != '\n') {
            pixels += glyphWidth(content[end]);
            if (content[end] == ' ') space = end;
            ++end;
        }
        if (end < used && content[end] != '\n' && content[end] != ' ') {
            if (space > start) end = space;
            else if (content[end] >= 0xdc00 && content[end] <= 0xdfff) --end;
        }
        rows[count++] = {start, end - start};
        start = end;
    }
    return count > 0;
}

bool load(const char *path, bool versionHeader) {
    if (!*readerHeading || !path) return false;
    FILE *file = fopen(path, "rb");
    if (!file) return false;
    char first[sizeof(readerHeading) + 2];
    bool match = true;
    if (versionHeader) {
        match = fgets(first, sizeof(first), file) != nullptr;
        if (match) {
            first[strcspn(first, "\r\n")] = 0;
            match = !strcmp(first, readerHeading);
        }
    }
    unsigned char bytes[MaxBytes + 1];
    size_t length = fread(bytes, 1, sizeof(bytes), file);
    bool ok = match && !ferror(file) && length <= MaxBytes;
    fclose(file);
    return ok && decode(bytes, length);
}

void render(bmw::PluginApp *app) {
    char heading[80] = {};
    size_t pages = (count + PageSize - 1) / PageSize;
    if (pages > 1) snprintf(heading, sizeof(heading), "%s   (%u/%u)", readerHeading,
                           unsigned(page + 1), unsigned(pages));
    else snprintf(heading, sizeof(heading), "%s", readerHeading);
    fprintf(stderr, "EntryStore %s page=%u/%u\n", description ? "description" : "notes", unsigned(page+1), unsigned(pages ? pages : 1));
    unsigned short title[80] = {};
    for (size_t i = 0; heading[i]; ++i) title[i] = static_cast<unsigned char>(heading[i]);
    app->updateModel(970, bmw::BasicString<unsigned short>(title));
    app->updateModel(974, bmw::TextID(count ? 938 : description ? 928 : 964));
    for (size_t i = 0; i < PageSize; ++i) {
        unsigned short line[Width + 1] = {};
        const size_t index = page * PageSize + i;
        if (index < count) memcpy(line, content + rows[index].start, rows[index].length * sizeof(*line));
        app->updateModel(971 + i, bmw::BasicString<unsigned short>(line));
    }
    // Page controls appear only where there is a page to turn to (store_update_layout.py IDs).
    app->setProperty(2975, 3, bmw::Parcel((page + 1) * PageSize < count));
    app->setProperty(2976, 3, bmw::Parcel(page > 0));
}
template<int direction> bool turn(void *owner, const bmw::Parcel &) {
    if (direction > 0 && (page + 1) * PageSize < count) ++page;
    if (direction < 0 && page) --page;
    render(static_cast<bmw::PluginApp *>(owner));
    return true;
}

evo::app::AppRunnable settle;
bmw::PluginApp *readerApp;
bool settling;
void settled(void *) {
    settling = false;
    render(readerApp);
}

bool openReader(bmw::PluginApp *app, const char *heading, const char *path, bool versionHeader) {
    snprintf(readerHeading, sizeof(readerHeading), "%s", heading ? heading : "");
    count = page = 0;
    bool available = load(path, versionHeader);
    if (!available) count = 0;
    app->updateModel(977, bmw::TextID(description ? 924 : 963));
    app->updateModel(975, bmw::TextID(description ? 967 : 965));
    app->updateModel(976, bmw::TextID(description ? 968 : 966));
    render(app);
    app->triggerEvent(6960);
    render(app);
    // Entering the reader again restores its last page controls once the HMI settled.
    if (!settling) {
        settling = true;
        readerApp = app;
        evo::app::postRunnable(app, settle, 600);
    }
    return available;
}
}

void showReleaseNotes(bmw::PluginApp *app, const char *version, const char *path, bool versionHeader) {
    description = false;
    bool available = openReader(app, version, path, versionHeader);
    fprintf(stderr, "EntryStore notes version=%s available=%d\n", readerHeading, available);
}
void showAppDescription(bmw::PluginApp *app, const char *id, const char *name, const char *path) {
    description = true;
    bool available = openReader(app, name, path, false);
    fprintf(stderr, "EntryStore description app=%s available=%d\n", id, available);
}
void registerReleaseNotes(bmw::PluginApp *app) {
    evo::app::makeRunnable(settle, settled);
    evo::app::addAction(app, 960, turn<1>);
    evo::app::addAction(app, 961, turn<-1>);
}
