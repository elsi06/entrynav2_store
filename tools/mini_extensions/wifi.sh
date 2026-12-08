#!/bin/sh
# Called by the HMI worker; the projection AP belongs exclusively to Android Auto.
set -eu
umask 077
export PATH=/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
iface=minihome
run=/run/mini-extensions
profiles=/var/local/data/mini-extensions
bin=/opt/app/usr/Platform/usr/sbin
if [ ! -x "$bin/wpa_cli" ] || [ ! -x "$bin/wpa_supplicant" ]; then
    bin=/opt/mini-extensions/emulator-bin
fi
mkdir -p "$run" "$profiles"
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
    if [ -x /opt/mini-extensions/store-network.sh ]; then
        interface="$iface" /opt/mini-extensions/store-network.sh deconfig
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
    "$bin/wpa_supplicant" -B -D nl80211 -i "$iface" -c "$run/wpa.conf" -P "$run/wpa.pid"
    i=0
    until [ -S "$run/ctrl/$iface" ]; do i=$((i+1)); [ "$i" -lt 20 ] || return 1; sleep 1; done
}
case "${1:-}" in
    lease)
        # udhcpc calls the dedicated hook below with interface/ip/subnet in its environment.
        exit 2;;
    off) off; message 'Heim-WLAN deaktiviert';;
    scan)
        start
        answer=$(cli scan)
        case "$answer" in OK|FAIL-BUSY) ;; *) message 'WLAN-Suche fehlgeschlagen'; exit 1;; esac
        sleep 4
        cli scan_results > "$run/scan.new"
        mv "$run/scan.new" "$run/scan"
        message 'Suche abgeschlossen';;
    internet)
        if /opt/mini-extensions/store-online; then
            message 'GitHub über Heim-WLAN erreichbar'
        else
            message 'GitHub über Heim-WLAN nicht erreichbar'
            exit 1
        fi;;
    connect)
        hex=${2:-}
        case "$hex" in ''|*[!0-9a-f]*) exit 2;; esac
        [ "${#hex}" -le 64 ] && [ $((${#hex} % 2)) -eq 0 ] || exit 2
        key=
        IFS= read -r key || true
        if [ -z "$key" ]; then
            [ -f "$profiles/$hex" ] || { message 'WLAN-Schlüssel erforderlich'; exit 1; }
            key=$(cat "$profiles/$hex")
        fi
        case "$key" in *[!0-9a-fA-F]*) exit 2;; esac
        [ "${#key}" -eq 64 ] || exit 2
        off
        trap 'if [ "$?" -ne 0 ]; then off; fi' EXIT
        trap 'exit 1' HUP INT TERM
        start
        # Keep the derived PSK in a private config, never in process arguments.
        printf 'ctrl_interface=%s/ctrl\nap_scan=1\nnetwork={\nssid=%s\npsk=%s\nkey_mgmt=WPA-PSK\nscan_ssid=1\n}\n' "$run" "$hex" "$key" > "$run/candidate"
        mv "$run/candidate" "$run/wpa.conf"
        [ "$(cli reconfigure)" = OK ]
        i=0
        until [ "$(cli status | sed -n 's/^wpa_state=//p')" = COMPLETED ]; do
            i=$((i+1))
            [ "$i" -lt 30 ] || { message 'Anmeldung fehlgeschlagen. Schlüssel oder Empfang prüfen.'; exit 1; }
            sleep 1
        done
        udhcpc -n -t 4 -T 3 -i "$iface" -p "$run/dhcp.pid" -s /opt/mini-extensions/lease.sh </dev/null >/dev/null 2>&1 || {
            message 'WLAN verbunden, DHCP fehlgeschlagen'; exit 1;
        }
        [ -s "$run/lease" ] || { message 'Keine DHCP-Adresse'; exit 1; }
        printf '%s\n' "$key" > "$profiles/$hex.new"
        mv "$profiles/$hex.new" "$profiles/$hex"
        printf '%s\n' "$hex" > "$run/current"
        message 'Verbunden';;
    *) exit 2;;
esac
