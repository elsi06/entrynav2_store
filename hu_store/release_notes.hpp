#pragma once
namespace bmw { class PluginApp; }
void registerReleaseNotes(bmw::PluginApp *app);
void showReleaseNotes(bmw::PluginApp *app, const char *version, const char *path, bool versionHeader);
