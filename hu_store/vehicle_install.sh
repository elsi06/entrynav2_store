#!/bin/sh
# Install the EntryNav2 Store with its vehicle updater from any signed Store
# release, or bring an existing installation to that release.
#   sh install.sh check|install RELEASE_DIR [allow-older] [any-firmware]
# Plans: fresh (nothing installed), integrate (initial installation without
# updater: add it, then stage), update (stage next to the active slot; the
# existing boot hook tries it and rolls back if Apps never opens), staged,
# current (verify only). On an installation with signed updates, an older
# bootstrap (update hook, fetcher, slot switch, Wi-Fi helpers) is brought up to
# the kit's generation; the installed release key and URL stay.
set -eu
umask 022
cd "$(dirname "$0")"
kit=$(pwd)
R=${ENTRY_STORE_TEST_ROOT:-}
fail() { echo "$*" >&2; exit 1; }
usage="Usage: sh install.sh check|install RELEASE_DIR [allow-older] [any-firmware]"
[ $# -ge 2 ] || fail "$usage"
op=$1
case "$op" in check|install) ;; *) fail "$usage" ;; esac
release=$(cd "$2" && pwd) || fail "Missing release directory"
shift 2
allow_older=
any_firmware=
for flag do
    case "$flag" in
        allow-older) allow_older=1 ;;
        any-firmware) any_firmware=1 ;;
        *) fail "$usage" ;;
    esac
done

root=$R/opt/entry-store
state=$R/var/local/data/entry-store/updater
bridge=$state/current
plugin_parent=$R/opt/hmi/data/ro/Plugins
plugin=$plugin_parent/MiniExtensions
helpers=$R/opt/mini-extensions
service=$R/etc/systemd/system/HmiMain3D.service
conf=$R/etc/systemd/system/HmiMain3D.service.d/50-entry-store.conf
files="VERSION libMiniExtensions.so MiniExtensions.manifest MiniExtensions.xml MiniExtensions_ALL_Texts.zip MiniExtensions_ALL_Images.zip LICENSE.md NOTICE"
code_files="store-fetch store-switch store-update.sh"
# The generation comes last, so an interrupted copy is repeated.
boot_files="$code_files release-url release.pem bootstrap-generation"
wifi_files="lease.sh wifi.sh access.sh store-ca.pem store-network.sh store-online"
openssl=/usr/bin/openssl
if [ -n "$R" ]; then openssl=openssl; fi

absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
link_is() { [ -L "$1" ] && [ "$(readlink "$1")" = "$2" ]; }
sha() { "$openssl" dgst -sha256 "$1" | awk '{print $NF}'; }
newer() {
    awk -v a="$1" -v b="$2" 'BEGIN {split(a,x,".");split(b,y,".")
        for(i=1;i<=3;i++){if(x[i]+0>y[i]+0)exit 0;if(x[i]+0<y[i]+0)exit 1}; exit 1}'
}
generation() {
    value=$(cat "$1" 2>/dev/null || echo 1)
    case "$value" in ''|0*|*[!0-9]*) echo 1 ;; *) echo "$value" ;; esac
}
mode_of() {
    case "$1" in
        store-fetch|store-switch|store-update.sh|*.sh|store-online|libMiniExtensions.so) echo 755 ;;
        *) echo 644 ;;
    esac
}

# --- the unit -------------------------------------------------------------
if [ -z "$R" ]; then
    [ "$(id -u)" = 0 ] && [ "$(uname -m)" = armv7l ] || fail "Expected an ARMv7 EntryEvo root session"
fi
firmware=$(head -n 1 "$R/etc/version" 2>/dev/null || true)
if ! grep -qxF "$firmware" "$kit/firmware"; then
    [ -n "$any_firmware" ] || fail "Firmware $firmware is not among the builds tested with this kit"
    echo "Warning: firmware $firmware is untested with this kit; continuing on request"
fi
mkdir -p "$R/run"
exec 9>"$R/run/entry-store-update.lock"
flock -n 9 || fail "Another Store installation or update is running"

# --- kit and signed release -------------------------------------------------
while read -r expected name; do
    [ "$(sha "$kit/$name")" = "$expected" ] || fail "Kit checksum mismatch: $name"
done < "$kit/SHA256SUMS"
for name in $boot_files; do grep -q " bootstrap/$name\$" "$kit/SHA256SUMS" || fail "Kit lacks $name"; done
for name in $wifi_files; do grep -q " wifi/$name\$" "$kit/SHA256SUMS" || fail "Kit lacks $name"; done
grep -q ' hmi.conf$' "$kit/SHA256SUMS" || fail "Kit lacks hmi.conf"
"$openssl" dgst -sha256 -verify "$kit/bootstrap/release.pem" -signature "$release/MANIFEST.sig" \
    "$release/MANIFEST" >/dev/null 2>&1 || fail "The release signature is not valid for this kit's Store key"
awk -v names="$files" 'BEGIN {n=split(names,a," ");for(i=1;i<=n;i++)allowed[a[i]]=1}
    NF!=2 || length($1)!=64 || $1~/[^a-f0-9]/ || (!($2 in allowed) && $2!="RELEASE_NOTES.txt") {bad=1}
    {if(seen[$2]++)bad=1}
    END{for (name in allowed)if(!seen[name])bad=1;exit bad}' "$release/MANIFEST" || fail "Unexpected release file list"
for name in $files; do
    digest=$(awk -v n="$name" '$2 == n && NF == 2 {print $1}' "$release/MANIFEST")
    [ -f "$release/$name" ] && [ ! -L "$release/$name" ] && [ "$(sha "$release/$name")" = "$digest" ] ||
        fail "Release file damaged: $name"
done
version=$(cat "$release/VERSION")
printf '%s\n' "$version" | grep -Eq '^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$' &&
    [ "$(wc -c < "$release/VERSION")" -eq $((${#version} + 1)) ] || fail "Invalid release version"
minimum=$(cat "$kit/min-version")
if newer "$minimum" "$version"; then fail "Store $version is older than $minimum, the oldest version this kit supports"; fi
kit_generation=$(generation "$kit/bootstrap/bootstrap-generation")
echo "Signed Store release $version verified"

if [ -z "$R" ]; then
    for file in "$release/libMiniExtensions.so" "$kit/bootstrap/store-fetch" "$kit/bootstrap/store-switch" "$kit/wifi/store-online"; do
        trace=$(LD_TRACE_LOADED_OBJECTS=1 LD_WARN=yes LD_BIND_NOW=yes LD_LIBRARY_PATH=/usr/local/lib:/opt/hmi/lib:/usr/lib:/lib \
            /lib/ld-linux-armhf.so.3 "$file" 2>&1) || fail "Dynamic loader failed for ${file##*/}"
        case "$trace" in *"not found"*|*"undefined symbol"*|*"not defined in file"*) fail "$trace" ;; esac
    done
    [ "$(stat -c %d /var/local)" != "$(stat -c %d /opt)" ] || fail "Separate writable /var/local required"
fi
[ -f "$service" ] && grep -q '^ExecStart=/opt/hmi/bin/HmiMain3D ' "$service" || fail "Unexpected HMI service"
[ ! -L "${conf%/*}" ] && [ ! -L "$conf" ] || fail "Unexpected HMI override link"
absent "$conf" || cmp -s "$conf" "$kit/hmi.conf" || fail "Conflicting HMI override: $conf"
for path in "$R/opt" "$R/opt/hmi" "$R/opt/hmi/data" "$R/opt/hmi/data/ro"; do
    [ -d "$path" ] && [ ! -L "$path" ] || fail "Unexpected directory: $path"
done
absent "$plugin_parent" || { [ -d "$plugin_parent" ] && [ ! -L "$plugin_parent" ]; } || fail "Unexpected plugin directory"
absent "$helpers" || link_is "$helpers" "$root/wifi" || fail "Wi-Fi helper path in use: $helpers"
absent "$plugin" || link_is "$plugin" "$root/current" || fail "Store plugin path in use: $plugin"
own_state() { link_is "$state/slots" "$root/slots" && [ -d "$state" ] && [ ! -L "$state" ]; }

# --- what to do -------------------------------------------------------------
installed=
slot=
if absent "$root"; then
    absent "$plugin" && absent "$helpers" || fail "Store links exist without $root"
    absent "$state" || { own_state && link_is "$state/current" slots/A; } || fail "Unexpected updater data in $state"
    plan=fresh
else
    [ -d "$root" ] && [ ! -L "$root" ] && [ -d "$root/slots" ] && [ ! -L "$root/slots" ] || fail "Unexpected $root"
    [ -d "$root/wifi" ] && [ ! -L "$root/wifi" ] || fail "Unexpected $root/wifi"
    case "$(readlink "$root/current" || true)" in
        slots/A)
            absent "$state" || { own_state && link_is "$state/current" slots/A; } || fail "Unexpected updater data in $state"
            slot=A
            plan=integrate ;;
        "$bridge")
            own_state || fail "Unexpected updater data in $state"
            case "$(readlink "$state/current" || true)" in
                slots/A) slot=A ;;
                slots/B) slot=B ;;
                *) fail "Unexpected active Store slot" ;;
            esac
            [ ! -e "$state/trial" ] || fail "A Store update is on trial. Start iDrive and open Apps once, then retry."
            plan=update ;;
        *) fail "Unexpected active Store slot" ;;
    esac
    installed=$(cat "$root/slots/$slot/VERSION")
    if [ "$installed" != "$version" ] && ! newer "$version" "$installed"; then
        [ -n "$allow_older" ] || fail "Store $installed is installed; select $version explicitly to go back to it"
    fi
    if [ "$plan" = update ] && [ -e "$state/pending" ]; then
        read -r prior candidate < "$state/pending" || fail "Unreadable pending update"
        staged=$(cat "$root/slots/$candidate/VERSION" 2>/dev/null || true)
        [ "$staged" = "$version" ] || fail "Store $staged is already staged; restart the head unit before another update"
        plan=staged
    elif [ "$plan" = update ] && [ "$installed" = "$version" ]; then
        plan=current
    fi
fi
# A bootstrap older than the kit's is refreshed, unless it trusts another Store key.
refresh=
installed_generation=
if [ "$plan" != fresh ]; then
    installed_generation=$(generation "$root/bootstrap-generation")
    if [ "$plan" != integrate ] && [ "$kit_generation" -gt "$installed_generation" ]; then
        if cmp -s "$kit/bootstrap/release.pem" "$root/release.pem"; then
            refresh=1
        else
            echo "Warning: the installed updater trusts another Store key; its bootstrap stays at generation $installed_generation"
        fi
    fi
fi
echo "@@kit_plan=$plan"
echo "@@kit_bootstrap=$kit_generation"
echo "@@kit_installed_bootstrap=$installed_generation"
echo "@@kit_refresh=${refresh:-0}"
echo "@@kit_version=$version"
echo "@@kit_installed=$installed"
case "$plan" in
    fresh) echo "Plan: install Store $version with signed updates" ;;
    integrate)
        if [ "$installed" = "$version" ]; then echo "Plan: add signed updates to Store $installed"
        else echo "Plan: add signed updates to Store $installed and stage $version"; fi ;;
    update) echo "Plan: stage Store $version next to $installed; it starts on trial at the next iDrive start" ;;
    staged) echo "Store $version is staged and starts on trial at the next iDrive start" ;;
    current)
        for name in $files; do
            cmp -s "$release/$name" "$root/slots/$slot/$name" || fail "Installed file differs from the signed release: $name"
        done
        echo "Store $version is installed and matches the signed release" ;;
esac
if [ -n "$refresh" ]; then
    echo "Plan: update the updater from generation $installed_generation to $kit_generation"
fi
[ "$op" = install ] || exit 0

# --- changes ------------------------------------------------------------------
root_mode=$(awk '$2=="/" && $3=="ext4" {split($4,a,","); m=a[1]} END {print m}' "$R/proc/mounts")
case "$root_mode" in ro|rw) ;; *) fail "Unexpected root filesystem" ;; esac
remounted=
tmp=
finish() {
    code=$?
    trap - EXIT HUP INT TERM
    if [ -n "$tmp" ]; then rm -rf "$tmp" || code=1; fi
    sync
    if [ -n "$remounted" ]; then mount -o remount,ro / || code=1; fi
    exit "$code"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
writable() {
    if [ "$root_mode" = ro ] && [ -z "$remounted" ] && [ -z "$R" ]; then
        mount -o remount,rw /
        remounted=1
    fi
}
install_file() {
    new=$(mktemp "${2%/*}/.entry-store.XXXXXX")
    cp "$1" "$new"
    chmod "$3" "$new"
    cmp -s "$1" "$new" || fail "Copy mismatch: $2"
    mv -f "$new" "$2"
}
copy_slot() {
    mkdir -m 755 "$1"
    for name in $files; do
        cp "$release/$name" "$1/$name"
        chmod "$(mode_of "$name")" "$1/$name"
        cmp -s "$release/$name" "$1/$name" || fail "Copy mismatch: $name"
    done
}
make_state() {
    absent "$state" || return 0
    mkdir -p "${state%/*}"
    work=$(mktemp -d "${state%/*}/.updater.XXXXXX")
    chmod 755 "$work"
    ln -s "$root/slots" "$work/slots"
    ln -s slots/A "$work/current"
    mv "$work" "$state"
}
install_conf() {
    if absent "$conf"; then
        mkdir -p "${conf%/*}"
        chmod 755 "${conf%/*}"
        install_file "$kit/hmi.conf" "$conf" 644
        conf_changed=1
    fi
}
stage() {
    case "$(readlink "$state/current")" in
        slots/A) prior=A; candidate=B ;;
        slots/B) prior=B; candidate=A ;;
        *) fail "Unexpected active Store slot" ;;
    esac
    incoming=$root/slots/.stage-$candidate
    rm -rf "$incoming"
    copy_slot "$incoming"
    sync
    rm -rf "$root/slots/$candidate"
    mv "$incoming" "$root/slots/$candidate"
    sync
    printf '%s %s\n' "$prior" "$candidate" > "$state/.pending-next"
    mv -f "$state/.pending-next" "$state/pending"
    sync
    echo "Store $version staged in slot $candidate; it starts on trial at the next iDrive start"
}
conf_changed=
case "$plan" in
    fresh)
        writable
        make_state
        tmp=$(mktemp -d "$R/opt/.entry-store.XXXXXX")
        chmod 755 "$tmp"
        for name in $boot_files; do cp "$kit/bootstrap/$name" "$tmp/$name"; chmod "$(mode_of "$name")" "$tmp/$name"; done
        mkdir -m 755 "$tmp/wifi" "$tmp/slots"
        for name in $wifi_files; do cp "$kit/wifi/$name" "$tmp/wifi/$name"; chmod "$(mode_of "$name")" "$tmp/wifi/$name"; done
        copy_slot "$tmp/slots/A"
        cp "$kit/SHA256SUMS" "$tmp/.base-kit-sums"
        chmod 644 "$tmp/.base-kit-sums"
        ln -s "$bridge" "$tmp/current"
        for name in $boot_files; do cmp -s "$kit/bootstrap/$name" "$tmp/$name" || fail "Copy mismatch: $name"; done
        for name in $wifi_files; do cmp -s "$kit/wifi/$name" "$tmp/wifi/$name" || fail "Copy mismatch: $name"; done
        sync
        mv "$tmp" "$root"
        tmp=
        echo "Installed Store $version" ;;
    integrate)
        writable
        for name in $boot_files; do install_file "$kit/bootstrap/$name" "$root/$name" "$(mode_of "$name")"; done
        for name in $wifi_files; do install_file "$kit/wifi/$name" "$root/wifi/$name" "$(mode_of "$name")"; done
        cp "$kit/SHA256SUMS" "$root/.base-kit-sums"
        make_state
        install_conf
        sync
        "$root/store-switch" enable-vehicle || fail "Could not enable signed updates"
        link_is "$root/current" "$bridge" || fail "Could not enable signed updates"
        echo "Signed updates enabled for Store $installed"
        if [ "$installed" != "$version" ]; then stage; fi ;;
    update)
        writable
        stage ;;
esac
if [ -n "$refresh" ]; then
    writable
    for name in $wifi_files; do install_file "$kit/wifi/$name" "$root/wifi/$name" "$(mode_of "$name")"; done
    for name in $code_files bootstrap-generation; do
        install_file "$kit/bootstrap/$name" "$root/$name" "$(mode_of "$name")"
    done
    cp "$kit/SHA256SUMS" "$root/.base-kit-sums"
    sync
    echo "Updater brought to generation $kit_generation"
fi
# Links last, so an interrupted run can be completed by running it again.
install_conf_if_needed() { if absent "$conf"; then writable; install_conf; fi; }
install_conf_if_needed
if absent "$helpers"; then writable; ln -s "$root/wifi" "$helpers"; fi
if absent "$plugin"; then
    writable
    mkdir -p "$plugin_parent"
    sync
    ln -s "$root/current" "$plugin"
fi
sync
if [ -n "$conf_changed" ] && [ -z "$R" ]; then systemctl daemon-reload; fi
echo "@@kit_result=$plan"
