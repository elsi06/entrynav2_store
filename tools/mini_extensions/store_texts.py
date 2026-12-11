"""Show the Store's iDrive texts in the language set on the head unit.

The HMI loads ``<locale>.txt`` from ``MiniExtensions_ALL_Texts.zip`` for the display language
chosen in iDrive. The layout builders write every label in English. ``localize`` replaces each
English label with its translation from ``texts.tsv`` for the language of that locale file and
keeps the English text where a translation is missing.

Rows of ``texts.tsv`` that carry an ``id`` and ``key`` are runtime messages of the C++ menus.
They are added to every locale under that text ID, and ``header`` declares them as ``T_<KEY>``
constants, so a menu shows them with ``bmw::TextID`` and the HMI picks the language itself.
Helper scripts name a runtime message by its key (for example ``@wifi_connected``).
"""
import csv
from pathlib import Path
import re
import zipfile

TABLE = Path(__file__).with_name("texts.tsv")
# Historical BMW text database locale identifiers. The HMI loads one of these files.
LOCALES = ("de", "en-UK", "en-US", "fr-FR", "fr-CA", "es-ES", "es-US", "it", "pt", "ru", "pl", "nl",
           "sv", "tr", "zh-CN", "ja", "ko")
RUNTIME_IDS = range(20000, 21000)


def load(path=TABLE):
    """Return the table rows and the translation languages it provides."""
    with open(path, encoding="utf-8", newline="") as stream:
        lines = [line for line in stream if line.strip() and not line.startswith("#")]
    reader = csv.DictReader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)
    fields = reader.fieldnames or []
    if fields[:3] != ["id", "key", "en"]:
        raise ValueError(f"{path}: expected the columns id, key, en, then one per language")
    languages = fields[3:]
    rows = list(reader)
    seen, ids, keys = set(), set(), set()
    for number, row in enumerate(rows, 2):
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{path}:{number}: wrong number of columns")
        english = row["en"]
        if not english or english != english.strip():
            raise ValueError(f"{path}:{number}: empty or padded English text")
        if row["id"] or row["key"]:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", row["key"]) or not row["id"].isdigit():
                raise ValueError(f"{path}:{number}: runtime rows need a numeric id and a lowercase key")
            if int(row["id"]) not in RUNTIME_IDS or row["id"] in ids or row["key"] in keys:
                raise ValueError(f"{path}:{number}: runtime id outside {RUNTIME_IDS} or reused")
            ids.add(row["id"])
            keys.add(row["key"])
        elif english in seen:
            raise ValueError(f"{path}:{number}: duplicate label {english!r}")
        else:
            seen.add(english)
    return rows, languages


def language(locale):
    return locale.split("-")[0]


def translations(rows, languages):
    """Map each language to {English text: translation} for the rows that translate it."""
    table = {lang: {} for lang in languages}
    for row in rows:
        for lang in languages:
            if row[lang]:
                if table[lang].setdefault(row["en"], row[lang]) != row[lang]:
                    raise ValueError(f"{row['en']!r} has two {lang} translations")
    return table


def runtime_lines(rows):
    return [f"{row['id']}={row['en']}" for row in rows if row["id"]]


def localize(archive, path=TABLE):
    """Add the runtime messages and translate every locale file of a text archive in place."""
    rows, languages = load(path)
    table = translations(rows, languages)
    with zipfile.ZipFile(archive) as catalog:
        files = {name: catalog.read(name).decode("utf-8") for name in catalog.namelist()}
    extra = runtime_lines(rows)
    with zipfile.ZipFile(archive, "w") as catalog:
        for name, content in files.items():
            words = table.get(language(name.removesuffix(".txt")), {})
            out = []
            for line in [*content.splitlines(), *extra]:
                key, sep, value = line.partition("=")
                out.append(f"{key}={words.get(value, value)}" if sep else line)
            catalog.writestr(name, "\n".join(out) + "\n")


def header(path=TABLE):
    """C++ declarations for the runtime messages (store_texts.h)."""
    rows, _ = load(path)
    runtime = [row for row in rows if row["id"]]
    out = ["// Generated from tools/mini_extensions/texts.tsv by store_texts.py. Do not edit.",
           "#pragma once", "#include <cstring>", "namespace storetext {", "enum : unsigned {"]
    out += [f"    T_{row['key'].upper()} = {row['id']}," for row in runtime]
    out += ["};", "struct Key { const char *name; unsigned id; };", "const Key keys[] = {"]
    out += [f'    {{"{row["key"]}", {row["id"]}}},' for row in runtime]
    out += ["};",
            "// Text ID of a helper's \"@key\" message, or 0 for plain text.",
            "inline unsigned lookup(const char *message) {",
            "    if (!message || message[0] != '@')",
            "        return 0;",
            "    for (const Key &key : keys)",
            "        if (!strcmp(key.name, message + 1))",
            "            return key.id;",
            "    return 0;",
            "}",
            "}  // namespace storetext", ""]
    return "\n".join(out)


def missing(archive_texts, lang, path=TABLE):
    """English labels of a built English locale file that the table does not translate."""
    rows, languages = load(path)
    words = translations(rows, languages).get(lang, {})
    labels = {line.partition("=")[2] for line in archive_texts.splitlines() if "=" in line}
    return sorted(label for label in labels if label and label not in words)
