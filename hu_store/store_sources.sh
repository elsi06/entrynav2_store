#!/bin/sh
# Discover a release, then pin its publisher key after confirmation in iDrive.
set -eu
umask 077
export LC_ALL=C
bb=/bin/busybox.nosuid
ssl=/usr/bin/openssl
tools=${0%/*}
sources=/var/local/data/entry-store/sources
preview=/run/entry-store-source-preview
op=${1:-}
input=${2:-}
case "$op" in
    discover) [ "$#" = 2 ] || exit 5 ;;
    trust) [ "$#" = 3 ] || exit 5 ;;
    *) exit 5 ;;
esac

case "$input" in *[!A-Za-z0-9_./-]*|*/*/*|./*|../*|*/.|*/..|/*|*/) exit 5;; */*) ;; *) exit 5;; esac
owner=${input%/*}
project=${input#*/}
case "$owner:$project" in [a-zA-Z0-9]*:[a-zA-Z0-9]*) ;; *) exit 5;; esac
[ "${#owner}" -le 39 ] && [ "${#project}" -le 100 ] || exit 5
fold() { printf '%s' "$1" | "$bb" tr 'A-Z' 'a-z'; }
requested=$(fold "$input")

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

if [ "$op" = discover ]; then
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
    "$bb" mv "$work" "$preview" || exit 6
    exit 0
fi

[ -d "$preview" ] && [ "$3" = "$("$bb" cat "$preview/FINGERPRINT")" ] || exit 5
canonical=$("$bb" cat "$preview/REPO") || exit 5
[ "$(fold "$canonical")" = "$requested" ] || exit 5
id=$("$bb" cat "$preview/ID") || exit 5
available || exit 7
# Rename on the same persistent filesystem makes incomplete enrollment invisible.
work=$("$bb" mktemp -d "$sources/.new.XXXXXX") || exit 6
trap '"$bb" rm -rf "$work"' EXIT
for field in NAME REPO FINGERPRINT KEY.pem CHANNEL; do
    "$bb" cp "$preview/$field" "$work/$field" || exit 6
done
"$bb" mv "$work" "$sources/$id" || exit 6
"$bb" sync
"$bb" rm -rf "$preview"
