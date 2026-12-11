#!/bin/sh
# Manage outbound IPv4 for the Store's WLAN station. All mutations use this lock.
set -efu
umask 077
export PATH=/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
run=/run/mini-extensions
prefs=/var/local/data/mini-extensions
helpers=$(dirname "$0")
iface=minihome
chain=ENTRY_STORE_WIFI
metric=32182
protocol=242
mkdir -p "$run" "$prefs"
exec 8>"$run/access.lock"
flock 8
mode=github
if [ -e "$prefs/access-mode" ]; then
    mode=$(cat "$prefs/access-mode")
    case "$mode" in github|full|off) ;; *) mode=off;; esac
fi
valid_ip() {
    printf '%s\n' "$1" | awk -F. 'NF!=4 || $1<1 || $1==127 || $1>=224 {exit 1}
        {for(i=1;i<=4;i++) if($i!~/^[0-9]+$/ || length($i)>3 || $i>255 || ($i~/^0./)) exit 1}'
}
clear_path() {
    if [ -s "$run/access-owner" ]; then
        read -r src gateway < "$run/access-owner"
        if iptables -S "$chain" >/dev/null 2>&1; then
            if iptables -S OUTPUT | grep -Fq -- "-j $chain"; then
                iptables -D OUTPUT -o "$iface" -s "$src/32" -j "$chain"
            fi
            iptables -F "$chain"
            iptables -X "$chain"
        fi
        if [ -f "$run/access-routes" ]; then
            while read -r target; do
                if ip route show proto "$protocol" dev "$iface" | grep -Fq -- "${target%/32} "; then
                    ip route del "$target" via "$gateway" dev "$iface" proto "$protocol" metric "$metric"
                fi
            done < "$run/access-routes"
        fi
        rm -f "$run/access-owner" "$run/access-routes"
    fi
}
route_to() {
    target=$1
    if [ "$target" != default ]; then
        valid_ip "$target" || return 1
        # Only add a host route in the absence of a more specific OEM route.
        paths=$(ip -4 route show match "$target/32")
        specific=$(printf '%s\n' "$paths" | awk 'NF && $1!="default" {print; exit}')
        if [ -n "$specific" ]; then
            case " $specific " in *" dev $iface "*) return 0;; *) return 1;; esac
        fi
        target=$target/32
    fi
    # Record intent before adding. Cleanup matches gateway, interface, protocol and metric.
    printf '%s\n' "$target" >> "$run/access-routes"
    ip route add "$target" via "$gateway" dev "$iface" proto "$protocol" metric "$metric"
}
open_path() {
    read -r src < "$run/store-source"
    read -r gateway < "$run/store-gateway"
    valid_ip "$src" && valid_ip "$gateway" || return 1
    ip -4 addr show dev "$iface" | grep -Fq "inet $src/" || return 1
    if iptables -S "$chain" >/dev/null 2>&1; then return 1; fi
    printf '%s %s\n' "$src" "$gateway" > "$run/access-owner"
    iptables -N "$chain"
    if [ "$mode" = full ]; then
        route_to default
        iptables -A "$chain" -j ACCEPT
    else
        while read -r server; do
            route_to "$server"
            iptables -A "$chain" -d "$server/32" -p udp --dport 53 -j ACCEPT
        done < "$run/store-dns"
    fi
    iptables -I OUTPUT 1 -o "$iface" -s "$src/32" -j "$chain"
}
allow_https() {
    valid_ip "$1" || return 1
    route_to "$1"
    iptables -A "$chain" -d "$1/32" -p tcp --dport 443 -j ACCEPT
}
apply_mode() {
    clear_path
    if [ "$mode" = full ] && [ -s "$run/store-gateway" ]; then
        trap 'clear_path' EXIT
        open_path
        trap - EXIT
    fi
}
case "$1" in
    set-access)
        case "${2:-}" in github|full|off) mode=$2;; *) exit 2;; esac
        # Persist off before closing the path. A later reconnect remains fail-closed.
        printf '%s\n' off > "$prefs/access-mode.new"
        mv "$prefs/access-mode.new" "$prefs/access-mode"
        apply_mode
        printf '%s\n' "$mode" > "$prefs/access-mode.new"
        mv "$prefs/access-mode.new" "$prefs/access-mode";;
    deconfig|bound|renew)
        [ "${interface:-}" = "$iface" ] || exit 2
        clear_path
        rm -f "$run/store-source" "$run/store-gateway" "$run/store-dns"
        [ "$1" != deconfig ] || exit 0
        valid_ip "$ip" || exit 1
        set -- ${router:-}
        [ "$#" -ge 1 ] && valid_ip "$1" || exit 0
        gateway=$1
        : > "$run/store-dns.new"
        for server in ${dns:-}; do
            valid_ip "$server" && printf '%s\n' "$server" >> "$run/store-dns.new"
        done
        [ -s "$run/store-dns.new" ] || exit 0
        mv "$run/store-dns.new" "$run/store-dns"
        printf '%s\n' "$ip" > "$run/store-source"
        printf '%s\n' "$gateway" > "$run/store-gateway"
        apply_mode;;
    internet|hop|check|stage)
        op=$1
        if [ "$op" = check ] || [ "$op" = stage ]; then
            # A Store plugin that passed its trial brings the bootstrap outside its slot up to date.
            if [ -f "$helpers/store-bootstrap.sh" ]; then
                sh "$helpers/store-bootstrap.sh" || echo "EntryStore bootstrap refresh failed" >&2
            fi
            read -r url < /opt/entry-store/release-url
            case "$url" in file:///export/*) exec /opt/entry-store/store-update.sh "$op";; esac
        fi
        [ "$mode" != off ] && [ -s "$run/store-gateway" ] || exit 1
        if [ "$mode" = github ]; then
            clear_path
            trap 'clear_path' EXIT
            trap 'exit 1' HUP INT TERM
            open_path
        fi
        case "$op" in
            internet) host=api.github.com;;
            hop)
                host=$2
                case "$3" in "https://$host/"*) ;; *) exit 1;; esac;;
            *) host=${url#https://}; host=${host%%/*};;
        esac
        resolver="$helpers/aa-fetch"
        [ -x "$resolver" ] || resolver="$helpers/store-online"
        addresses=$("$resolver" --addresses "$host")
        [ -n "$addresses" ] || exit 1
        for address in $addresses; do
            valid_ip "$address" || exit 1
            if [ "$mode" = github ]; then allow_https "$address"; fi
        done
        if [ "$op" = check ] || [ "$op" = stage ]; then
            if [ "$host" = github.com ] && [ "$mode" = github ]; then
                assets=$("$resolver" --addresses release-assets.githubusercontent.com)
                for address in $assets; do allow_https "$address"; done
            fi
            /opt/entry-store/store-update.sh "$op"
        else
            read -r src < "$run/store-source"
            first=$(printf '%s\n' "$addresses" | head -n 1)
            if [ "$op" = internet ]; then
                set -- https://api.github.com/zen /dev/null 12 ''
            else
                set -- "$3" "$4" 45 '%{http_code}\n%{redirect_url}'
            fi
            /usr/bin/curl -q --user-agent EntryNav2-Store --interface "$src" --noproxy '*' \
                --resolve "$host:443:$first" --cacert /opt/mini-extensions/store-ca.pem \
                --silent --fail --max-time "$3" --output "$2" --write-out "$4" "$1"
        fi;;
    *) exit 2;;
esac
