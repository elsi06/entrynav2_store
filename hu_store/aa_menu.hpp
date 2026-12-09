#pragma once
namespace bmw { class PluginApp; }
void registerAndroidAuto(bmw::PluginApp*);
void registerRepositories(bmw::PluginApp*);
void openRepositoryApp(const char *id, const char *name, const char *repository);
