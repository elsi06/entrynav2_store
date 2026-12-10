#!/bin/sh
# Package contains store-update.sh, store-switch, hmi.conf, SHA256SUMS and this installer.
set -eu
umask 077
cd "$(dirname "$0")"
kit=$(pwd)
root=/opt/entry-store
state=/var/local/data/entry-store/updater
conf=/etc/systemd/system/HmiMain3D.service.d/50-entry-store.conf
fail() { echo "$*" >&2; exit 1; }
hash() { openssl dgst -sha256 "$1" | awk '{print $NF}'; }
[ "$(id -u)" = 0 ] && [ "$(head -n 1 /etc/version)" = 202402191339 ] || fail "Unsupported firmware"
case "${1:-}" in check|install) ;; *) fail 'Expected check or install';; esac
exec 9>/run/entry-store-update.lock
flock -n 9 || fail "Store busy"
[ -f "$root/.first-install-sums" ] && [ "$(cat "$root/slots/A/VERSION")" = 0.2.0 ] || fail "Expected the initial 0.2.0 installation"
[ "$(readlink /opt/hmi/data/ro/Plugins/MiniExtensions)" = "$root/current" ] || fail "Unexpected plugin link"
[ -f /etc/systemd/system/HmiMain3D.service ] && grep -q '^ExecStart=/opt/hmi/bin/HmiMain3D ' /etc/systemd/system/HmiMain3D.service || fail "Unexpected HMI service"
[ "$(stat -c %d /var/local)" != "$(stat -c %d /opt)" ] || fail "Separate writable /var/local required"
for path in /var/local/data /var/local/data/entry-store "$root"; do [ -d "$path" ] && [ ! -L "$path" ] || fail "Unexpected $path"; done
case "$(readlink "$root/current")" in slots/A|"$state/current") ;; *) fail "Unexpected active slot";; esac
for file in store-update.sh store-switch hmi.conf; do
    expected=$(awk -v f="$file" '$2==f {print $1}' SHA256SUMS)
    [ "$(hash "$file")" = "$expected" ] || fail "Package checksum failed: $file"
done
for file in store-update.sh store-switch; do
    old=$(awk -v f="$file" '$2==f {print $1}' "$root/.first-install-sums")
    sum=$(hash "$root/$file")
    [ "$sum" = "$old" ] || [ "$sum" = "$(hash "$file")" ] || fail "Unexpected installed $file"
done
[ ! -L "${conf%/*}" ] && [ ! -L "$conf" ] || fail "Unexpected override link"
[ ! -e "$conf" ] || cmp -s "$conf" hmi.conf || fail "Conflicting override"
[ ! -L "$state" ] || fail "Unexpected updater link"
if [ -e "$state" ]; then
    [ -d "$state/slots" ] && [ ! -L "$state/slots" ] && [ "$(readlink "$state/current")" = slots/A ] &&
        [ "$(readlink "$state/slots/A")" = "$root/slots/A" ] || fail "Unexpected updater data"
fi
echo "Migration preflight OK"
[ "$1" = install ] || exit 0
if [ "$(readlink "$root/current")" = "$state/current" ] && [ -f "$conf" ]; then
    cmp -s store-switch "$root/store-switch" && cmp -s store-update.sh "$root/store-update.sh"
    echo "Updater already integrated"; exit 0
fi
if [ ! -d "$state" ]; then
    work=$(mktemp -d "${state%/*}/.updater.XXXXXX")
    mkdir "$work/slots"
    ln -s "$root/slots/A" "$work/slots/A"
    ln -s slots/A "$work/current"
    mv "$work" "$state"
fi
mode=$(awk '$2=="/" && $3=="ext4" {split($4,a,",");print a[1]}' /proc/mounts)
case "$mode" in ro|rw) ;; *) fail "Unexpected root mount";; esac
cleanup() {
    code=$?
    trap - EXIT HUP INT TERM
    sync
    if [ "$mode" = ro ]; then mount -o remount,ro / || code=1; fi
    exit "$code"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
if [ "$mode" = ro ]; then mount -o remount,rw /; fi
install_file() {
    new=$(mktemp "${2%/*}/.store-update.XXXXXX")
    cp "$1" "$new"
    chmod "$3" "$new"
    cmp -s "$1" "$new" || fail "Copy mismatch"
    mv -f "$new" "$2"
}
install_file store-switch "$root/store-switch" 755
install_file store-update.sh "$root/store-update.sh" 755
mkdir -p "${conf%/*}"
chmod 755 "${conf%/*}"
install_file hmi.conf "$conf" 644
sync
"$root/store-switch" enable-vehicle
[ "$(cat "$root/current/VERSION")" = 0.2.0 ]
echo "Updater integrated; OEM HMI executable retained"
