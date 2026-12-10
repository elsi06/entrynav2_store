#!/bin/sh
# DHCP hook for store traffic bound to the home WLAN's leased address.
set -eu
umask 077
[ "${interface:-}" = minihome ] || exit 1
run=/run/mini-extensions
table=32182
priority=22182

# Older HU kernels lack policy routing. Never let a table operation affect the main table.
ip -4 rule show >/dev/null 2>&1 || exit 0

clear_path() {
    if [ -s "$run/store-source" ]; then
        read -r old < "$run/store-source"
        ip rule del pref "$priority" from "$old/32" table "$table" 2>/dev/null || :
        ip route flush table "$table" dev "$interface" 2>/dev/null || :
    fi
    rm -f "$run/store-source" "$run/store-dns"
}
case "$1" in
    deconfig) clear_path;;
    bound|renew)
        clear_path
        set -f
        set -- ${router:-}
        [ "$#" -gt 0 ] || exit 0
        gateway=$1
        set -- ${dns:-}
        [ "$#" -gt 0 ] || exit 0
        # Refuse an occupied routing table or rule slot.
        [ -z "$(ip route show table "$table" 2>/dev/null)" ] || exit 1
        if ip rule show | grep -q "^$priority:"; then exit 1; fi
        printf '%s\n' "$ip" > "$run/store-source"
        trap 'clear_path' EXIT
        ip route add "$gateway/32" dev "$interface" scope link table "$table"
        ip route add default via "$gateway" dev "$interface" table "$table"
        ip rule add pref "$priority" from "$ip/32" table "$table"
        printf '%s\n' "$@" > "$run/store-dns"
        trap - EXIT;;
esac
