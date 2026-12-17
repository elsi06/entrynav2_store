#pragma once
namespace bmw { class PluginApp; }
void registerStoreUpdate(bmw::PluginApp*);

void confirmStoreTrial();
// Adds a line to the vehicle updater's store.log, which survives restarts.
void storeLog(const char *event);
