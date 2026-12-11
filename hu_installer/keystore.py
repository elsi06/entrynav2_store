"""Optionally remember the head unit's root password in the system's own store:
Windows Credential Manager, the macOS login keychain or the Linux Secret
Service (secret-tool). Nothing is stored unless the user asks for it."""
from __future__ import annotations

import shutil
import subprocess
import sys

SERVICE = "EntryNav2Store"


def _target(account: str) -> str:
    return f"{SERVICE}:{account}"


# ---- Windows ------------------------------------------------------------------
def _windows():
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CREDENTIAL, advapi


def _win_get(account: str) -> str | None:
    ctypes, CREDENTIAL, advapi = _windows()
    pointer = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW(_target(account), 1, 0, ctypes.byref(pointer)):
        return None
    try:
        blob = ctypes.string_at(pointer.contents.CredentialBlob, pointer.contents.CredentialBlobSize)
        return blob.decode("utf-16-le")
    finally:
        advapi.CredFree(pointer)


def _win_set(account: str, secret: str) -> bool:
    ctypes, CREDENTIAL, advapi = _windows()
    blob = secret.encode("utf-16-le")
    buffer = ctypes.create_string_buffer(blob, len(blob))
    credential = CREDENTIAL(Type=1, TargetName=_target(account), CredentialBlobSize=len(blob),
                            CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)),
                            Persist=2, UserName=account)  # CRED_PERSIST_LOCAL_MACHINE
    return bool(advapi.CredWriteW(ctypes.byref(credential), 0))


def _win_delete(account: str) -> None:
    _, _, advapi = _windows()
    advapi.CredDeleteW(_target(account), 1, 0)


# ---- macOS --------------------------------------------------------------------
def _mac():
    import ctypes
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    u32, vp = ctypes.c_uint32, ctypes.c_void_p
    security.SecKeychainFindGenericPassword.argtypes = [vp, u32, ctypes.c_char_p, u32, ctypes.c_char_p,
                                                        ctypes.POINTER(u32), ctypes.POINTER(vp), ctypes.POINTER(vp)]
    security.SecKeychainAddGenericPassword.argtypes = [vp, u32, ctypes.c_char_p, u32, ctypes.c_char_p,
                                                       u32, ctypes.c_char_p, ctypes.POINTER(vp)]
    security.SecKeychainItemModifyAttributesAndData.argtypes = [vp, vp, u32, ctypes.c_char_p]
    security.SecKeychainItemFreeContent.argtypes = [vp, vp]
    security.SecKeychainItemDelete.argtypes = [vp]
    core.CFRelease.argtypes = [vp]
    return ctypes, security, core


def _mac_find(account: str, want_data: bool):
    ctypes, security, core = _mac()
    service, name = SERVICE.encode(), account.encode()
    length, data, item = ctypes.c_uint32(), ctypes.c_void_p(), ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(None, len(service), service, len(name), name,
                                                     ctypes.byref(length), ctypes.byref(data), ctypes.byref(item))
    if status != 0:
        return None, None
    secret = ctypes.string_at(data, length.value).decode("utf-8") if want_data else None
    security.SecKeychainItemFreeContent(None, data)
    return secret, item


def _mac_get(account: str) -> str | None:
    secret, item = _mac_find(account, True)
    if item:
        _mac()[2].CFRelease(item)
    return secret


def _mac_set(account: str, secret: str) -> bool:
    ctypes, security, core = _mac()
    data = secret.encode("utf-8")
    _, item = _mac_find(account, False)
    if item:
        status = security.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
        core.CFRelease(item)
        return status == 0
    service, name = SERVICE.encode(), account.encode()
    return security.SecKeychainAddGenericPassword(None, len(service), service, len(name), name,
                                                  len(data), data, None) == 0


def _mac_delete(account: str) -> None:
    _, item = _mac_find(account, False)
    if item:
        _, security, core = _mac()
        security.SecKeychainItemDelete(item)
        core.CFRelease(item)


# ---- Linux --------------------------------------------------------------------
def _linux_get(account: str) -> str | None:
    result = subprocess.run(["secret-tool", "lookup", "service", SERVICE, "account", account],
                            capture_output=True, text=True, timeout=20)
    return result.stdout.rstrip("\n") if result.returncode == 0 and result.stdout else None


def _linux_set(account: str, secret: str) -> bool:
    result = subprocess.run(["secret-tool", "store", "--label", f"{SERVICE} head unit {account}",
                             "service", SERVICE, "account", account], input=secret, text=True,
                            capture_output=True, timeout=30)
    return result.returncode == 0


def _linux_delete(account: str) -> None:
    subprocess.run(["secret-tool", "clear", "service", SERVICE, "account", account],
                   capture_output=True, timeout=20)


# ---- public -------------------------------------------------------------------
def available() -> bool:
    if sys.platform in ("win32", "darwin"):
        return True
    return sys.platform.startswith("linux") and shutil.which("secret-tool") is not None


def get(account: str) -> str | None:
    try:
        if sys.platform == "win32":
            return _win_get(account)
        if sys.platform == "darwin":
            return _mac_get(account)
        if available():
            return _linux_get(account)
    except (OSError, AttributeError, UnicodeDecodeError, subprocess.SubprocessError):
        return None
    return None


def set(account: str, secret: str) -> bool:  # noqa: A001 - mirrors get/delete
    try:
        if sys.platform == "win32":
            return _win_set(account, secret)
        if sys.platform == "darwin":
            return _mac_set(account, secret)
        if available():
            return _linux_set(account, secret)
    except (OSError, AttributeError, subprocess.SubprocessError):
        return False
    return False


def delete(account: str) -> None:
    try:
        if sys.platform == "win32":
            _win_delete(account)
        elif sys.platform == "darwin":
            _mac_delete(account)
        elif available():
            _linux_delete(account)
    except (OSError, AttributeError, subprocess.SubprocessError):
        pass
