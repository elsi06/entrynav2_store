// Two signed offline releases, installed on the emulator's private writable disk.
#define _GLIBCXX_USE_CXX11_ABI 0
#include "bmw_framework.hpp"
#include "release_notes.hpp"
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <string>
#include <vector>

extern "C" unsigned char* SHA256(const unsigned char*, size_t, unsigned char*);
namespace {
using std::string;
const char rootPath[] = "/opt/entry-store-aa";
#define root string(rootPath)
#define active (root + "/active")
#define cache string("/opt/mini-extensions/aa-cache/")
const char *bin = "/opt/aa", *plugin = "/opt/hmi/data/ro/Plugins/EntryAad";
const char *first = "0.13.0-rc.23", *latest = "1.0.0";
struct File { const char *version, *group, *name; int mode; const char *digest; };
const File files[] = {
#include "aa_files.inc"
};

struct Notes { const char *version, *digest; };
const Notes releaseNotes[] = {
#include "aa_notes.inc"
};

string linkValue(const string& path) {
    char buf[256];
    const ssize_t n = readlink(path.c_str(), buf, sizeof(buf));
    return n > 0 ? string(buf, n) : "";
}
bool absent(const string& path) {
    struct stat st;
    return lstat(path.c_str(), &st) < 0 && errno == ENOENT;
}
bool compatibleLink(const string& path, const char* group) {
    return absent(path) || linkValue(path) == active + "/" + group;
}
bool removeFile(const string& path) { return !unlink(path.c_str()) || errno == ENOENT; }
bool removeDir(const string& path) { return !rmdir(path.c_str()) || errno == ENOENT; }

bool cleanup(const string& slot, const char *version) {
    for (const File& f : files)
        if (!strcmp(f.version,version) && !removeFile(slot+"/"+f.group+"/"+f.name)) return false;
    return removeDir(slot+"/bin") && removeDir(slot+"/plugin") && removeDir(slot);
}
bool readVerified(const string& src, const char* digest, std::vector<unsigned char>& bytes) {
    FILE* input = fopen(src.c_str(),"rb");
    if (!input) return false;
    unsigned char block[8192];
    size_t n;
    while ((n=fread(block,1,sizeof(block),input)) && bytes.size()<2*1024*1024)
        bytes.insert(bytes.end(),block,block+n);
    bool ok = feof(input) && !ferror(input) && !bytes.empty();
    fclose(input);
    if (!ok) return false;
    unsigned char hash[32];
    char hex[65];
    SHA256(bytes.data(),bytes.size(),hash);
    for(int i=0;i<32;++i) snprintf(hex+2*i,3,"%02x",hash[i]);
    return !strcmp(hex, digest);
}
bool copyFile(const File& f, const string& slot) {
    std::vector<unsigned char> bytes;
    if (!readVerified(cache + f.version + "/" + f.name, f.digest, bytes)) return false;
    string target=slot+"/"+f.group+"/"+f.name;
    int fd=open(target.c_str(),O_WRONLY|O_CREAT|O_EXCL,f.mode);
    if(fd<0) return false;
    bool ok = !fchmod(fd,f.mode) && write(fd,bytes.data(),bytes.size())==(ssize_t)bytes.size() && !fsync(fd);
    return close(fd)==0 && ok;
}
bool expose(const string& path,const char* group) {
    string target=active+"/"+group;
    return linkValue(path)==target || !symlink(target.c_str(),path.c_str());
}
bool change(int action) {
    const string current=linkValue(active);
    if (!compatibleLink(bin,"bin") || !compatibleLink(plugin,"plugin")) return false;
    if (!current.empty() && current!=first && current!=latest) return false;
    if (action==3) {
        if (!removeFile(active) || !removeFile(bin) || !removeFile(plugin)) return false;
        return cleanup(root+"/"+first,first) && cleanup(root+"/"+latest,latest)
            && removeFile(root+"/next") && removeDir(root);
    }
    const char* version=action==1 && absent(cache+latest) ? first : latest;
    if ((action==1 && !absent(active)) || (action==2 && current!=first)) return false;
    if (mkdir(root.c_str(),0755) && errno!=EEXIST) return false;
    const string slot=root+"/"+version;
    if (!cleanup(slot,version) || mkdir(slot.c_str(),0755) || mkdir((slot+"/bin").c_str(),0755)
        || mkdir((slot+"/plugin").c_str(),0755)) return false;
    for(const File& f:files)
        if (!strcmp(f.version,version) && !copyFile(f,slot)) { cleanup(slot,version); return false; }
    const string next=root+"/next";
    if (!expose(bin,"bin") || !expose(plugin,"plugin") || !removeFile(next)
        || symlink(version,next.c_str()) || rename(next.c_str(),active.c_str())) return false;
    sync();
    return true;
}
const char* offeredVersion() {
    return absent(cache + latest) ? first : latest;
}

bool openNotes(bmw::PluginApp* app) {
    const char* version = offeredVersion();
    const string path = cache + version + "/RELEASE_NOTES";
    for (const Notes& notes : releaseNotes) {
        if (strcmp(notes.version, version)) continue;
        std::vector<unsigned char> bytes;
        if (!readVerified(path, notes.digest, bytes)) return false;
        showReleaseNotes(app, version, path.c_str(), false);
        fprintf(stderr, "EntryStore Android Auto notes version=%s\n", version);
        return true;
    }
    return false;
}

template<int action> bool select(void* owner,const bmw::Parcel&) {
    auto* app=static_cast<bmw::PluginApp*>(owner);
    if(action==0) app->triggerEvent(6900);
    bool ok = action == 4 ? openNotes(app) : action == 0 || change(action);
    const string v=linkValue(active);
    const bool external=!compatibleLink(bin,"bin") || !compatibleLink(plugin,"plugin");
    const int label=external ? 923 : !ok ? 922 : v==first ? 920 : v==latest ? 921 : 919;
    app->updateModel(911,bmw::TextID(label));
    fprintf(stderr,"EntryStore Android Auto action=%d version=%s ok=%d\n",action,v.c_str(),ok);
    return true;
}
}
void registerAndroidAuto(bmw::PluginApp* app) {
    using evo::app::addAction;
    addAction(app,900,select<0>); addAction(app,901,select<1>);
    addAction(app,902,select<2>); addAction(app,903,select<3>);
    addAction(app,904,select<4>);
}
