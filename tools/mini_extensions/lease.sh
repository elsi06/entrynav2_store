#!/bin/sh
# Restrict DHCP changes to the home interface. Keep ENET, projection and DNS intact.
set -eu
umask 077
[ "${interface:-}" = minihome ] || exit 1
case "$1" in
    bound|renew)
        /bin/busybox.nosuid ifconfig "$interface" "$ip" netmask "${subnet:-255.255.255.0}" up
        printf '%s\n' "$ip" > /run/mini-extensions/lease.new
        mv /run/mini-extensions/lease.new /run/mini-extensions/lease;;
    deconfig)
        /bin/busybox.nosuid ifconfig "$interface" 0.0.0.0
        rm -f /run/mini-extensions/lease;;
esac

network=$(dirname "$0")/store-network.sh
if [ -x "$network" ]; then
    "$network" "$1"
fi
