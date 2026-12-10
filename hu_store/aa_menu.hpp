#pragma once
namespace bmw { class PluginApp; }
bool canRestartAndroidAuto();
void androidAutoRestartStatus(bool success);
// Opens the app screen again with controls for the current state.
void returnToAppScreen();
void registerAndroidAuto(bmw::PluginApp*);
void registerRepositories(bmw::PluginApp*);
void openRepositoryApp(const char *id, const char *name, const char *repository);
