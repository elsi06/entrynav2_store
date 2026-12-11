#!/bin/sh
# Called by the HMI worker; the projection AP belongs exclusively to Android Auto.
set -eu
umask 077
export PATH=/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
iface=minihome
run=/run/mini-extensions
profiles=/var/local/data/mini-extensions
helpers=$(dirname "$0")
bin=/opt/app/usr/Platform/usr/sbin
if [ ! -x "$bin/wpa_cli" ] || [ ! -x "$bin/wpa_supplicant" ]; then
    bin=/opt/mini-extensions/emulator-bin
fi
mkdir -p "$run" "$profiles"
# Serialize profile edits, manual connections and startup workers across HMI reloads.
exec 9>"$run/wifi.lock"
flock -n 9 || exit 1
valid_id() {
    case "$1" in ''|*[!0-9a-f]*) return 1;; esac
    [ "${#1}" -le 64 ] && [ $((${#1} % 2)) -eq 0 ]
}
valid_key() {
    case "$1" in *[!0-9a-fA-F]*) return 1;; esac
    [ "${#1}" -eq 64 ]
}
profile_exists() { [ -f "$profiles/$1" ] && [ ! -L "$profiles/$1" ]; }
cli() { "$bin/wpa_cli" -p "$run/ctrl" -i "$iface" "$@"; }
# The menu shows @key as that runtime text of texts.tsv, in the iDrive language. Store plugins
# before 0.2.5 show the message itself, so they get the German text wifi.sh wrote then: a Store
# update can bring this helper to a head unit that later restores such a plugin.
store_version=/opt/entry-store/current/VERSION
legacy_menu() {
    version=$(cat "$store_version" 2>/dev/null) || return 1
    version=${version%%-*}
    major=${version%%.*}; rest=${version#*.}; minor=${rest%%.*}; patch=${rest#*.}
    case "$major.$minor.$patch" in *[!0-9.]*|*..*|.*|*.) return 1;; esac
    [ "$major" -eq 0 ] && { [ "$minor" -lt 2 ] || { [ "$minor" -eq 2 ] && [ "$patch" -lt 5 ]; }; }
}
legacy_text() {
    case "$1" in
        @wifi_disabled) echo 'Heim-WLAN deaktiviert';;
        @wifi_scan_failed) echo 'WLAN-Suche fehlgeschlagen';;
        @wifi_scan_done) echo 'Suche abgeschlossen';;
        @wifi_access_saved) echo 'Internetzugriff gespeichert';;
        @wifi_access_failed) echo 'Internetzugriff konnte nicht gesetzt werden';;
        @wifi_github_ok) echo 'GitHub über Heim-WLAN erreichbar';;
        @wifi_github_failed) echo 'GitHub über Heim-WLAN nicht erreichbar';;
        @wifi_auto_on) echo 'Automatisch verbinden: ein';;
        @wifi_auto_off) echo 'Automatisch verbinden: aus';;
        @wifi_deleted) echo 'WLAN gelöscht';;
        @wifi_key_required) echo 'WLAN-Schlüssel erforderlich';;
        @wifi_login_failed) echo 'Anmeldung fehlgeschlagen. Schlüssel oder Empfang prüfen.';;
        @wifi_dhcp_failed) echo 'WLAN verbunden, DHCP fehlgeschlagen';;
        @wifi_no_dhcp) echo 'Keine DHCP-Adresse';;
        @wifi_connected) echo 'Verbunden';;
        *) echo "$1";;
    esac
}
message() {
    text=$1
    if legacy_menu; then text=$(legacy_text "$1"); fi
    printf '%s\n' "$text" > "$run/msg.new"; mv "$run/msg.new" "$run/message"
}
stop_dhcp() {
    if [ -f "$run/dhcp.pid" ]; then
        pid=$(cat "$run/dhcp.pid")
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        if [ -r "/proc/$pid/cmdline" ] && tr '\000' '\n' < "/proc/$pid/cmdline" | grep -q "^${iface}$"; then
            kill "$pid" 2>/dev/null || true
            i=0
            while [ -d "/proc/$pid" ] && [ "$i" -lt 4 ]; do sleep 1; i=$((i+1)); done
        fi
        rm -f "$run/dhcp.pid"
    fi
}
off() {
    stop_dhcp
    if [ -x "$helpers/store-network.sh" ]; then
        interface="$iface" "$helpers/store-network.sh" deconfig
    fi
    if [ -S "$run/ctrl/$iface" ]; then
        cli terminate >/dev/null 2>&1 || true
        i=0
        while [ -S "$run/ctrl/$iface" ] && [ "$i" -lt 4 ]; do sleep 1; i=$((i+1)); done
    fi
    if [ -f "$run/owner" ] && [ -e "/sys/class/net/$iface" ]; then iw dev "$iface" del; fi
    rm -f "$run/owner" "$run/wpa.conf" "$run/current" "$run/candidate" "$run/lease" "$run/wpa.pid"
}
start() {
    if [ -S "$run/ctrl/$iface" ] && [ "$(cli ping 2>/dev/null)" = PONG ]; then return; fi
    off
    iw phy phy0 interface add "$iface" type managed
    : > "$run/owner"
    echo 0 > "/proc/sys/net/ipv6/conf/$iface/accept_ra"
    ip link set "$iface" up
    printf 'ctrl_interface=%s/ctrl\nap_scan=1\n' "$run" > "$run/wpa.conf"
    "$bin/wpa_supplicant" -B -D nl80211 -i "$iface" -c "$run/wpa.conf" -P "$run/wpa.pid" 9>&-
    i=0
    until [ -S "$run/ctrl/$iface" ]; do i=$((i+1)); [ "$i" -lt 20 ] || return 1; sleep 1; done
}
add_network() {
    printf 'network={\nssid=%s\npsk=%s\nid_str="%s"\nkey_mgmt=WPA-PSK\nscan_ssid=1\n}\n' "$1" "$2" "$1" >> "$run/candidate"
}
case "${1:-}" in
    lease)
        # udhcpc calls the dedicated hook below with interface/ip/subnet in its environment.
        exit 2;;
    off) : > "$run/paused"; off; message @wifi_disabled;;
    scan)
        start
        answer=$(cli scan)
        case "$answer" in OK|FAIL-BUSY) ;; *) message @wifi_scan_failed; exit 1;; esac
        sleep 4
        cli scan_results > "$run/scan.new"
        mv "$run/scan.new" "$run/scan"
        message @wifi_scan_done;;
    set-access)
        if "$helpers/access.sh" set-access "$2"; then
            message @wifi_access_saved
        else
            message @wifi_access_failed
            exit 1
        fi;;
    internet)
        if "$helpers/access.sh" internet; then
            message @wifi_github_ok
        else
            message @wifi_github_failed
            exit 1
        fi;;
    auto-on|auto-off|forget)
        hex=${2:-}
        valid_id "$hex" && profile_exists "$hex" || exit 2
        case "$1" in
            auto-on)
                mkdir -p "$profiles/auto"
                : > "$profiles/auto/$hex"
                message @wifi_auto_on;;
            auto-off)
                rm -f "$profiles/auto/$hex"
                message @wifi_auto_off;;
            forget)
                if [ "$(cat "$run/current" 2>/dev/null)" = "$hex" ]; then off; fi
                rm -f "$profiles/auto/$hex" "$profiles/$hex"
                message @wifi_deleted;;
        esac;;
    connect|restore)
        if [ "$1" = restore ]; then
            [ ! -e "$run/paused" ] && [ ! -s "$run/lease" ] || exit 0
            set -- restore "$profiles"/auto/*
            [ -f "$2" ] || exit 0
            i=0
            until [ -e /sys/class/ieee80211/phy0 ]; do
                i=$((i+1)); [ "$i" -lt 20 ] || exit 1; sleep 1
            done
        else
            hex=${2:-}
            valid_id "$hex" || exit 2
            key=
            IFS= read -r key || true
            if [ -z "$key" ]; then
                profile_exists "$hex" || { message @wifi_key_required; exit 1; }
                key=$(cat "$profiles/$hex")
            fi
            valid_key "$key" || exit 2
        fi
        trap 'if [ "$?" -ne 0 ]; then off; fi' EXIT
        trap 'exit 1' HUP INT TERM
        off
        start
        printf 'ctrl_interface=%s/ctrl\nap_scan=1\n' "$run" > "$run/candidate"
        if [ "$1" = restore ]; then
            shift
            for flag do
                hex=${flag##*/}
                valid_id "$hex" && profile_exists "$hex" || continue
                key=$(cat "$profiles/$hex")
                valid_key "$key" && add_network "$hex" "$key"
            done
            mode=restore
        else
            add_network "$hex" "$key"
            mode=connect
        fi
        mv "$run/candidate" "$run/wpa.conf"
        [ "$(cli reconfigure)" = OK ]
        i=0
        while :; do
            association=$(cli status)
            [ "$(printf '%s\n' "$association" | sed -n 's/^wpa_state=//p')" = COMPLETED ] && break
            i=$((i+1))
            [ "$i" -lt 30 ] || { message @wifi_login_failed; exit 1; }
            sleep 1
        done
        joined=$(printf '%s\n' "$association" | sed -n 's/^id_str=//p')
        valid_id "$joined" || exit 1
        if [ "$mode" = restore ]; then
            [ -f "$profiles/auto/$joined" ] && profile_exists "$joined" || exit 1
            # Pin the chosen profile so udhcpc and current refer to the same network.
            id=$(printf '%s\n' "$association" | sed -n 's/^id=//p')
            case "$id" in ''|*[!0-9]*) exit 1;; esac
            [ "$(cli select_network "$id")" = OK ] || exit 1
        else
            [ "$joined" = "$hex" ] || exit 1
        fi
        udhcpc -n -t 4 -T 3 -i "$iface" -p "$run/dhcp.pid" -s "$helpers/lease.sh" 9>&- </dev/null >/dev/null 2>&1 || {
            message @wifi_dhcp_failed; exit 1;
        }
        [ -s "$run/lease" ] || { message @wifi_no_dhcp; exit 1; }
        if [ "$mode" = connect ]; then
            printf '%s\n' "$key" > "$profiles/$hex.new"
            mv "$profiles/$hex.new" "$profiles/$hex"
            rm -f "$run/paused"
        fi
        printf '%s\n' "$joined" > "$run/current"
        message @wifi_connected;;
    *) exit 2;;
esac
