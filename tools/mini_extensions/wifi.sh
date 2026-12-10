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
message() { printf '%s\n' "$1" > "$run/msg.new"; mv "$run/msg.new" "$run/message"; }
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
    off) : > "$run/paused"; off; message 'Heim-WLAN deaktiviert';;
    scan)
        start
        answer=$(cli scan)
        case "$answer" in OK|FAIL-BUSY) ;; *) message 'WLAN-Suche fehlgeschlagen'; exit 1;; esac
        sleep 4
        cli scan_results > "$run/scan.new"
        mv "$run/scan.new" "$run/scan"
        message 'Suche abgeschlossen';;
    set-access)
        if "$helpers/access.sh" set-access "$2"; then
            message 'Internetzugriff gespeichert'
        else
            message 'Internetzugriff konnte nicht gesetzt werden'
            exit 1
        fi;;
    internet)
        if "$helpers/access.sh" internet; then
            message 'GitHub über Heim-WLAN erreichbar'
        else
            message 'GitHub über Heim-WLAN nicht erreichbar'
            exit 1
        fi;;
    auto-on|auto-off|forget)
        hex=${2:-}
        valid_id "$hex" && profile_exists "$hex" || exit 2
        case "$1" in
            auto-on)
                mkdir -p "$profiles/auto"
                : > "$profiles/auto/$hex"
                message 'Automatisch verbinden: ein';;
            auto-off)
                rm -f "$profiles/auto/$hex"
                message 'Automatisch verbinden: aus';;
            forget)
                if [ "$(cat "$run/current" 2>/dev/null)" = "$hex" ]; then off; fi
                rm -f "$profiles/auto/$hex" "$profiles/$hex"
                message 'WLAN gelöscht';;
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
                profile_exists "$hex" || { message 'WLAN-Schlüssel erforderlich'; exit 1; }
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
            [ "$i" -lt 30 ] || { message 'Anmeldung fehlgeschlagen. Schlüssel oder Empfang prüfen.'; exit 1; }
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
            message 'WLAN verbunden, DHCP fehlgeschlagen'; exit 1;
        }
        [ -s "$run/lease" ] || { message 'Keine DHCP-Adresse'; exit 1; }
        if [ "$mode" = connect ]; then
            printf '%s\n' "$key" > "$profiles/$hex.new"
            mv "$profiles/$hex.new" "$profiles/$hex"
            rm -f "$run/paused"
        fi
        printf '%s\n' "$joined" > "$run/current"
        message 'Verbunden';;
    *) exit 2;;
esac
