**Download one file, the one for your computer:**

| Your computer | Download |
|---|---|
| Windows 10 or 11 | **EntryNav2-Store-Installer-Windows.exe** |
| Mac with an M1, M2, M3 or newer chip | **EntryNav2-Store-Installer-Mac.zip** |
| Mac with an Intel chip | **EntryNav2-Store-Installer-Python.pyz** (needs Python 3.8 or newer) |
| Linux PC | **EntryNav2-Store-Installer-Linux-x64** |
| Raspberry Pi or other Linux on ARM | **EntryNav2-Store-Installer-Linux-ARM64** |

Then follow the [install guide](https://github.com/elsi06/entrynav2_store/blob/main/docs/INSTALL-GUIDE.md). The installer downloads the Store by itself, so you need nothing from the other releases.

The remaining files are only for checking and licensing: `SHA256SUMS` (checksums), `LICENSE` and `DISCLAIMER.md`. Ignore **Source code**.

The programs are not signed with an Apple or Microsoft certificate, so the first start shows a warning. The guide shows how to open them. `gh attestation verify FILE --repo elsi06/entrynav2_store` confirms where a program was built.

Licensed under PolyForm Noncommercial 1.0.0, see `LICENSE`. Use at your own risk, see `DISCLAIMER.md`.

Required Notice: Copyright (c) 2026 elsi06 (https://github.com/elsi06/entrynav2_store)
