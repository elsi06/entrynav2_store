#!/bin/sh
# Adapter for original upstream signed UPDATE packages. Lifecycle is shared with native apps.
set -eu
umask 077
bb=/bin/busybox.nosuid
openssl=/usr/bin/openssl
case "$0" in /*) tools=${0%/*} ;; *) exit 1 ;; esac
app=android-auto
source=Jiraiya43/EntryNav2-Android-Auto
case "${1:-}" in
    delete) [ "$#" = 1 ]; exec "$tools/store-install" delete "$app" "$source" ;;
    install|update) [ "$#" = 4 ] ;;
    *) exit 1 ;;
esac
action=$1
version=$2
archive=$3
case "$archive" in /*) ;; *) archive="$PWD/$archive" ;; esac
digest=$4
[ "${#digest}" = 64 ]
case "$digest" in *[!0123456789abcdef]*) exit 1 ;; esac
# The comparator also validates both full semver strings before tar processing.
rc=0
"$tools/store-install" compare "$version" "$version" || rc=$?
[ "$rc" = 2 ]
work=$("$bb" mktemp -d /tmp/aa-verify.XXXXXX)
trap '"$bb" rm -rf "$work"' EXIT
cd "$work"
"$tools/aa-unpack" snapshot "$archive"
hash=$("$openssl" dgst -sha256 archive)
[ "${hash##* }" = "$digest" ]
"$tools/aa-unpack" unpack "$version"
"$openssl" dgst -sha256 -verify "$tools/aa-release-key.pem" -signature UPDATE.sig UPDATE >/dev/null
{
    printf 'entrynav2-android-auto update 1\nversion %s\n' "$version"
    while read -r mode size path staged; do
        hash=$("$openssl" dgst -sha256 "$staged") || exit 1
        printf 'file %s %s %s %s\n' "$mode" "$size" "${hash##* }" "$path"
    done < records
} > expected
# Bind all and only the seven fixed payloads to their signed names, modes,
# sizes and hashes. The publisher may reorder file records.
"$bb" head -n 2 expected > expected.head
"$bb" head -n 2 UPDATE > signed.head
"$bb" cmp expected.head signed.head
"$bb" tail -n +3 expected | LC_ALL=C "$bb" sort > expected.files
"$bb" tail -n +3 UPDATE | LC_ALL=C "$bb" sort > signed.files
"$bb" cmp expected.files signed.files
"$tools/store-install" "$action" "$app" "$source" "$version" "$work/slot"
