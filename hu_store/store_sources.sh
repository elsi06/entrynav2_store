#!/bin/sh
# Discover a release, then pin its publisher key after confirmation in iDrive
# or after matching the key fingerprint listed in the signed Store catalog.
# Exit codes: 4 download, 5 invalid, 6 storage, 7 taken, 8 older catalog or key generation,
# 9 key differs from the catalog, 10 publisher key revoked, 11 catalog expired.
set -eu
umask 077
export LC_ALL=C
bb=/bin/busybox.nosuid
ssl=/usr/bin/openssl
tools=${0%/*}
state=/var/local/data/entry-store
sources=$state/sources
catalog=$state/catalog
preview=/run/entry-store-source-preview
# Catalog checks. The release key outside the update slots is the trust root for every format.
. "$tools/catalog-lib.sh"
op=${1:-}
case "$op" in
    discover) [ "$#" = 2 ] ;;
    trust) [ "$#" = 3 ] ;;
    catalog-refresh) [ "$#" = 1 ] ;;
    catalog-add) [ "$#" = 2 ] ;;
    *) false ;;
esac || exit 5

fold() { printf '%s' "$1" | "$bb" tr 'A-Z' 'a-z'; }
use_repository() {
    input=$1
    case "$input" in *[!A-Za-z0-9_./-]*|*/*/*|./*|../*|*/.|*/..|/*|*/) return 1;; */*) ;; *) return 1;; esac
    owner=${input%/*}
    project=${input#*/}
    case "$owner:$project" in [a-zA-Z0-9]*:[a-zA-Z0-9]*) ;; *) return 1;; esac
    [ "${#owner}" -le 39 ] && [ "${#project}" -le 100 ] || return 1
    requested=$(fold "$input")
}
case "$op" in
    discover|trust) use_repository "$2" || exit 5 ;;
    catalog-add) case "$2" in ''|*[!a-z0-9-]*) exit 5;; esac ;;
esac

exec 9>/run/entry-store-source-lock
"$bb" flock -n 9 || exit 6
"$bb" mkdir -p "$sources" || exit 6
[ -s "$tools/reserved-ids" ] && [ -s "$tools/reserved-repos" ] || exit 6

available() {
    case "$id" in android-auto|entryaad|miniextensions) return 1;; esac
    if "$bb" grep -Fxq "$id" "$tools/reserved-ids"; then return 1; else [ "$?" = 1 ] || return 1; fi
    if "$bb" grep -Fxq "$requested" "$tools/reserved-repos"; then return 1; else [ "$?" = 1 ] || return 1; fi
    [ ! -e "$sources/$id" ] || return 1
    installed=$("$tools/store-install" status "$id" "$canonical") || return 1
    [ -z "$installed" ] || return 1
    for entry in "$sources"/*; do
        [ -d "$entry" ] || continue
        saved=$("$bb" cat "$entry/REPO") || return 1
        [ "$(fold "$saved")" != "$requested" ] || return 1
    done
}

# Whether the verified saved catalog revokes this fingerprint. Without a valid format 3 catalog the
# driver's own comparison of the fingerprint is the only check, as before format 3.
revoked() {
    saved_catalog_valid && catalog_revokes "$1"
}

discover() {
    "$bb" rm -rf "$preview"
    work=$("$bb" mktemp -d /run/entry-store-source.XXXXXX) || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    channel=entrynav2-store-v1
    base=https://raw.githubusercontent.com/$input/$channel
    if ! "$tools/aa-fetch" "$base/store-source.txt" "$work/store-source.txt"; then
        channel=latest
        base=https://github.com/$input/releases/latest/download
        "$tools/aa-fetch" "$base/store-source.txt" "$work/store-source.txt" || exit 4
    fi
    printf '%s\n' "$channel" > "$work/CHANNEL"
    [ "$("$bb" wc -c < "$work/store-source.txt")" -le 8192 ] || exit 5
    for asset in store-source-key.pem store-source.txt.sig; do
        "$tools/aa-fetch" "$base/$asset" "$work/$asset" || exit 4
        [ "$("$bb" wc -c < "$work/$asset")" -le 8192 ] || exit 5
    done
    descriptor=$work/store-source.txt
    "$ssl" rsa -pubin -in "$work/store-source-key.pem" -pubout -out "$work/KEY.pem" || exit 5
    "$ssl" dgst -sha256 -verify "$work/KEY.pem" -signature "$work/store-source.txt.sig" "$descriptor" || exit 5
    "$bb" awk -v repo="$requested" '
        NR==1 && $0=="entrynav2-store-source 1" {next}
        NR==2 && /^app [a-z][a-z0-9-]*$/ && length(substr($0,5))<=48 {next}
        NR==3 && /^name [a-zA-Z0-9][a-zA-Z0-9 ._()-]*$/ && length(substr($0,6))<=40 {next}
        NR==4 && tolower($0)=="source "repo {next}
        {bad=1}
        END {exit (bad || NR!=4)}' "$descriptor" || exit 5
    "$bb" awk 'NR==2{print substr($0,5)}' "$descriptor" > "$work/ID"
    "$bb" awk 'NR==3{print substr($0,6)}' "$descriptor" > "$work/NAME"
    "$bb" awk 'NR==4{print substr($0,8)}' "$descriptor" > "$work/REPO"
    id=$("$bb" cat "$work/ID")
    canonical=$("$bb" cat "$work/REPO")
    name=$("$bb" cat "$work/NAME")
    # Compare canonical bytes as well: awk implementations can omit embedded NULs.
    printf 'entrynav2-store-source 1\napp %s\nname %s\nsource %s\n' "$id" "$name" "$canonical" > "$work/canonical"
    "$bb" cmp "$descriptor" "$work/canonical" >/dev/null || exit 5
    available || exit 7
    "$ssl" rsa -pubin -in "$work/KEY.pem" -pubout -outform DER -out "$work/key.der" || exit 5
    digest=$("$ssl" dgst -sha256 "$work/key.der") || exit 5
    fingerprint=${digest##* }
    case "$fingerprint" in *[!0-9a-fA-F]*) exit 5;; esac
    [ "${#fingerprint}" = 64 ] || exit 5
    printf '%s\n' "$fingerprint" | "$bb" tr 'a-f' 'A-F' > "$work/FINGERPRINT"
    if revoked "$("$bb" cat "$work/FINGERPRINT")"; then exit 10; fi
    "$bb" mv "$work" "$preview" || exit 6
}

trust() {
    [ -d "$preview" ] && [ "$1" = "$("$bb" cat "$preview/FINGERPRINT")" ] || exit 5
    canonical=$("$bb" cat "$preview/REPO") || exit 5
    [ "$(fold "$canonical")" = "$requested" ] || exit 5
    id=$("$bb" cat "$preview/ID") || exit 5
    available || exit 7
    if revoked "$1"; then "$bb" rm -rf "$preview"; exit 10; fi
    # Rename on the same persistent filesystem makes incomplete enrollment invisible.
    work=$("$bb" mktemp -d "$sources/.new.XXXXXX") || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    for field in NAME REPO FINGERPRINT KEY.pem CHANNEL; do
        "$bb" cp "$preview/$field" "$work/$field" || exit 6
    done
    "$bb" mv "$work" "$sources/$id" || exit 6
    "$bb" sync
    "$bb" rm -rf "$preview"
}

if [ "$op" = catalog-refresh ]; then
    url=$("$bb" cat "$tools/catalog-url") || exit 5
    case "$url" in *[!A-Za-z0-9_./:-]*) exit 5;; https://raw.githubusercontent.com/*/*/*) ;; *) exit 5;; esac
    work=$("$bb" mktemp -d /run/entry-store-catalog.XXXXXX) || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    # Prefer format 3, signed with the catalog key that catalog-key.txt delegates. Fall back to
    # format 2, then 1, both signed with the release key, only until this head unit has accepted
    # the newer format, so a missing file cannot bring back a catalog without its newer lines.
    version=3
    name=store-catalog-3.txt
    key=$catalog_root
    if "$tools/aa-fetch" "$url/$name" "$work/$name"; then
        for asset in catalog-key.txt catalog-key.txt.sig catalog-key.pem; do
            "$tools/aa-fetch" "$url/$asset" "$work/$asset" || exit 4
        done
        delegation_valid "$work" || exit 5
        known=0
        if [ -f "$state/catalog-key-generation" ]; then known=$("$bb" cat "$state/catalog-key-generation") || exit 6; fi
        case "$known" in ''|*[!0-9]*) exit 6;; esac
        # A higher generation retires every earlier catalog key on this head unit.
        newer_or_same "$generation" "$known" || exit 8
        fresh_generation=$generation
        key=$work/catalog-key.pem
    else
        [ ! -f "$state/catalog-3-serial" ] || exit 4
        version=2
        name=store-catalog-2.txt
        if ! "$tools/aa-fetch" "$url/$name" "$work/$name"; then
            [ ! -f "$state/catalog-2-serial" ] || exit 4
            version=1
            name=store-catalog.txt
            "$tools/aa-fetch" "$url/$name" "$work/$name" || exit 4
        fi
    fi
    "$tools/aa-fetch" "$url/$name.sig" "$work/$name.sig" || exit 4
    catalog_valid "$work/$name" "$version" "$key" || exit 5
    fresh=$serial
    # Each format keeps its own serial. Format 1 keeps the file name older Stores use.
    serial_file=$state/catalog-serial
    [ "$version" = 1 ] || serial_file=$state/catalog-$version-serial
    saved=0
    if [ -f "$serial_file" ]; then saved=$("$bb" cat "$serial_file") || exit 6; fi
    case "$saved" in ''|*[!0-9]*) exit 6;; esac
    # Never return to an older signed catalog, which could re-list a withdrawn or revoked key.
    newer_or_same "$fresh" "$saved" || exit 8
    if [ "$fresh" = "$saved" ] && saved_catalog_valid && [ "$format" = "$version" ]; then
        "$bb" cmp "$work/$name" "$catalog/store-catalog.txt" >/dev/null || exit 5
        # Same catalog. Save it again only if its delegation changed, for example to a new key.
        [ "$version" = 3 ] && ! "$bb" cmp "$work/catalog-key.txt" "$catalog/catalog-key.txt" >/dev/null || exit 0
    fi
    "$bb" mkdir -p "$catalog" || exit 6
    printf '%s\n' "$fresh" > "$state/.catalog-serial-next" || exit 6
    "$bb" mv "$state/.catalog-serial-next" "$serial_file" || exit 6
    # The key comes first. A crash before the catalog follows leaves a pair that does not verify,
    # which blocks catalog apps until the next refresh instead of trusting an unverified file.
    if [ "$version" = 3 ]; then
        printf '%s\n' "$fresh_generation" > "$state/.catalog-key-generation-next" || exit 6
        "$bb" mv "$state/.catalog-key-generation-next" "$state/catalog-key-generation" || exit 6
        for asset in catalog-key.pem catalog-key.txt catalog-key.txt.sig; do
            "$bb" cp "$work/$asset" "$catalog/.$asset-next" || exit 6
            "$bb" mv "$catalog/.$asset-next" "$catalog/$asset" || exit 6
        done
    fi
    # iDrive lists the saved catalog under one name, whichever format it holds.
    for suffix in '' .sig; do
        "$bb" cp "$work/$name$suffix" "$catalog/.store-catalog.txt$suffix-next" || exit 6
        "$bb" mv "$catalog/.store-catalog.txt$suffix-next" "$catalog/store-catalog.txt$suffix" || exit 6
    done
    "$bb" sync
    exit 0
fi

if [ "$op" = catalog-add ]; then
    wanted=$2
    saved_catalog_valid || exit 5
    # A format 3 catalog past its expiry may miss newer revocations, so it vouches for no new key.
    if catalog_expired; then exit 11; fi
    entry=$("$bb" awk -v id="$wanted" 'NR>2 && $1=="app" && $2==id {print $3 " " $4}' "$catalog/store-catalog.txt")
    [ -n "$entry" ] || exit 5
    pinned=${entry%% *}
    if catalog_revokes "$pinned"; then exit 10; fi
    use_repository "${entry#* }" || exit 5
    discover
    # The catalog vouches for this key, which replaces the manual comparison.
    if [ "$("$bb" cat "$preview/ID")" != "$wanted" ] ||
       [ "$("$bb" cat "$preview/FINGERPRINT")" != "$pinned" ]; then
        "$bb" rm -rf "$preview"
        exit 9
    fi
    trust "$pinned"
    exit 0
fi

if [ "$op" = discover ]; then
    discover
    exit 0
fi
trust "$3"
