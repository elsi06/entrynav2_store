#pragma once
namespace bmw { class PluginApp; }
// Shows UTF-8 text in a raDataModel. Fixed texts use bmw::TextID instead (store_texts.h).
void updateText(bmw::PluginApp *app, unsigned model, const char *utf8);
bool canRestartAndroidAuto();
void androidAutoRestartStatus(bool success);
// Opens the app screen again with controls for the current state.
void returnToAppScreen();
void registerAndroidAuto(bmw::PluginApp*);
void registerRepositories(bmw::PluginApp*);
void openRepositoryApp(const char *id, const char *name, const char *repository);
