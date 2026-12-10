#!/bin/sh
# Run from a privately extracted, locally built package on the matching head unit.
# Install the initial Store plugin for a hardware trial. Keep the OEM HMI launcher.
set -eu
cd "$(dirname "$0")"
kit=$(pwd)
root=/opt/entry-store
helpers=/opt/mini-extensions
parent=/opt/hmi/data/ro/Plugins
plugin=$parent/MiniExtensions
fail() { echo "$*" >&2; exit 1; }
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
matches_link() { [ -L "$1" ] && [ "$(readlink "$1")" = "$2" ]; }

verify() {
    while read -r expected name; do
        sum=$(/usr/bin/openssl dgst -sha256 "$1/$name") || return 1
        [ "${sum##* }" = "$expected" ] || { echo "Checksum mismatch: $name" >&2; return 1; }
    done < "$kit/SHA256SUMS"
}

case "${1:-}" in check|install) ;; *) fail "Usage: sh first_install.sh check|install" ;; esac
[ "$(id -u)" = 0 ] && [ "$(uname -m)" = armv7l ] || fail "Expected an ARMv7 EntryEvo root session"
[ "$(cat firmware)" = "$(head -n 1 /etc/version)" ] && [ -x /opt/hmi/bin/HmiMain3D ] || fail "Firmware mismatch"
exec 9>/run/entry-store-first-install.lock
flock -n 9 || fail "Another installer is running"
verify "$kit/payload"
for path in /opt /opt/hmi /opt/hmi/data /opt/hmi/data/ro; do
    [ -d "$path" ] && [ ! -L "$path" ] || fail "Unexpected directory: $path"
done
if ! absent "$parent"; then
    [ -d "$parent" ] && [ ! -L "$parent" ] || fail "Unexpected plugin directory"
fi
if ! absent "$root"; then
    [ -d "$root" ] && [ ! -L "$root" ] && cmp -s "$kit/SHA256SUMS" "$root/.first-install-sums" &&
        matches_link "$root/current" slots/A && verify "$root" || fail "Another Store installation exists"
fi
absent "$helpers" || matches_link "$helpers" "$root/wifi" || fail "Wi-Fi helper path in use"
absent "$plugin" || matches_link "$plugin" "$root/current" || fail "Store plugin path in use"
trace=$(LD_TRACE_LOADED_OBJECTS=1 LD_WARN=yes LD_BIND_NOW=yes LD_LIBRARY_PATH=/usr/local/lib:/opt/hmi/lib:/usr/lib:/lib \
    /lib/ld-linux-armhf.so.3 "$kit/payload/slots/A/libMiniExtensions.so" 2>&1) || fail "Dynamic loader failed"
case "$trace" in *"not found"*|*"undefined symbol"*|*"not defined in file"*) fail "$trace" ;; esac
echo "Firmware, package checksums and plugin dependencies OK"
[ "$1" = install ] || exit 0
if [ -d "$root" ] && matches_link "$helpers" "$root/wifi" && matches_link "$plugin" "$root/current"; then
    echo "Store $(cat "$root/current/VERSION") already installed"; exit 0
fi
# Publish the fully verified tree first, the visible plugin link last. A retry
# can finish linking an interrupted installation of this exact package.
root_mode=$(awk '$2=="/" && $3=="ext4" {split($4,a,",");print a[1]}' /proc/mounts)
case "$root_mode" in ro|rw) ;; *) fail "Unexpected root filesystem" ;; esac
tmp=
cleanup() {
    status=$?
    trap - EXIT HUP INT TERM
    if [ -n "$tmp" ]; then rm -rf "$tmp" || status=1; fi
    sync
    if [ "$root_mode" = ro ]; then mount -o remount,ro / || status=1; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
if [ "$root_mode" = ro ]; then mount -o remount,rw /; fi
if absent "$root"; then
    tmp=$(mktemp -d /opt/.entry-store.XXXXXX)
    cp -R "$kit/payload/." "$tmp/"
    cp "$kit/SHA256SUMS" "$tmp/.first-install-sums"
    chmod 755 "$tmp"
    ln -s slots/A "$tmp/current"
    verify "$tmp"
    sync
    mv "$tmp" "$root"
    tmp=
fi
if absent "$helpers"; then ln -s "$root/wifi" "$helpers"; fi
mkdir -p "$parent"
sync
if absent "$plugin"; then ln -s "$root/current" "$plugin"; fi
verify "$root"
echo "Installed Store $(cat "$plugin/VERSION")"
