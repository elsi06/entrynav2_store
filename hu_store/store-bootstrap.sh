#!/bin/sh
# Bring the Store bootstrap outside both slots (update hook, fetcher, slot
# switch, Wi-Fi helpers) up to the generation carried by the running Store
# plugin. access.sh runs this from the plugin's helper directory before each
# update check. It acts only on the vehicle updater layout and only once the
# running plugin has passed its trial, so a release that cannot open the Apps
# menu never replaces the bootstrap. The release key, the release URL and the
# CA bundle are never replaced here.
set -eu
umask 022
R=${ENTRY_STORE_TEST_ROOT:-}
src=$(cd "$(dirname "$0")" && pwd)
root=$R/opt/entry-store
state=$R/var/local/data/entry-store/updater
code="store-fetch store-switch store-update.sh"
wifi="lease.sh wifi.sh access.sh store-network.sh store-online"

generation() {
    value=$(cat "$1" 2>/dev/null || echo 1)
    case "$value" in ''|0*|*[!0-9]*) echo 1 ;; *) echo "$value" ;; esac
}
[ -f "$src/boot-generation" ] || exit 0
new=$(generation "$src/boot-generation")
old=$(generation "$root/bootstrap-generation")
[ "$new" -gt "$old" ] || exit 0
[ -L "$root/current" ] && [ "$(readlink "$root/current")" = "$state/current" ] || exit 0
[ -d "$state" ] && [ ! -L "$state" ] && [ -d "$root/wifi" ] && [ ! -L "$root/wifi" ] || exit 0
[ ! -e "$state/trial" ] || exit 0
for name in $code $wifi; do [ -s "$src/boot-$name" ] || exit 1; done

mkdir -p "$R/run"
exec 9>"$R/run/entry-store-update.lock"
flock -n 9 || exit 0
mode=$(awk '$2=="/" && $3=="ext4" {split($4,a,","); m=a[1]} END {print m}' "$R/proc/mounts")
case "$mode" in ro|rw) ;; *) exit 1 ;; esac
tmp=
finish() {
    result=$?
    trap - EXIT HUP INT TERM
    if [ -n "$tmp" ]; then rm -f "$tmp" || result=1; fi
    sync
    if [ "$mode" = ro ] && [ -z "$R" ]; then mount -o remount,ro / || result=1; fi
    exit "$result"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
if [ "$mode" = ro ] && [ -z "$R" ]; then mount -o remount,rw /; fi
put() {
    tmp=$(mktemp "${2%/*}/.entry-store.XXXXXX")
    cp "$1" "$tmp"
    chmod "$3" "$tmp"
    cmp -s "$1" "$tmp"
    mv -f "$tmp" "$2"
    tmp=
}
# Each file is replaced atomically; the generation is written last, so an
# interrupted refresh is repeated at the next check.
for name in $wifi; do put "$src/boot-$name" "$root/wifi/$name" 755; done
for name in $code; do put "$src/boot-$name" "$root/$name" 755; done
tmp=$(mktemp "$root/.entry-store.XXXXXX")
printf '%s\n' "$new" > "$tmp"
chmod 644 "$tmp"
mv -f "$tmp" "$root/bootstrap-generation"
tmp=
sync
printf 'bootstrap %s\n' "$new" >> "$R/run/entry-store-boot.log"
if [ ! -L "$state/store.log" ]; then
    printf '%s bootstrap %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$new" >> "$state/store.log" 2>/dev/null || :
fi
