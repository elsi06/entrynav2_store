"""POSIX shell run on the head unit. Each script prints ordinary log lines and
machine-readable lines of the form '@@key=value' or '@@name_begin' ... '@@name_end'.

Arguments are passed as validated tokens; secrets and archives arrive on
standard input, never on a command line."""

COMMON = r"""
exec 2>&1
kv() { printf '@@%s=%s\n' "$1" "$(printf '%s' "$2" | tr -d '\r\n' | cut -c1-400)"; }
link_of() { if [ -L "$1" ]; then readlink "$1"; elif [ -e "$1" ]; then echo '(not a link)'; fi; }
state_of() { if [ -L "$1" ]; then echo link; elif [ -d "$1" ]; then echo present; elif [ -e "$1" ]; then echo other; else echo absent; fi; }
free_kb() { df -k "$1" 2>/dev/null | awk 'NR>1 {v=$(NF-2)} END {print v}'; }
hmi_pid() { { pidof HmiMain3D 2>/dev/null || pgrep -x HmiMain3D 2>/dev/null; } | awk '{print $1; exit}'; }
"""

STATUS = r"""
S=/opt/entry-store
U=/var/local/data/entry-store/updater
W=/var/local/data/mini-extensions
kv uid "$(id -u)"
kv arch "$(uname -m)"
kv firmware "$(head -n 1 /etc/version 2>/dev/null)"
kv root_mode "$(awk '$2=="/" && $3=="ext4" {split($4,a,","); m=a[1]} END {print m}' /proc/mounts)"
kv free_opt_kb "$(free_kb /opt)"
kv free_tmp_kb "$(free_kb /tmp)"
kv free_var_local_kb "$(free_kb /var/local)"
kv epoch "$(date +%s)"
kv uptime_s "$(cut -d. -f1 /proc/uptime)"
kv store "$(state_of $S)"
kv store_sums_sha "$( [ -f $S/.first-install-sums ] && openssl dgst -sha256 $S/.first-install-sums | awk '{print $NF}')"
kv current_link "$(link_of $S/current)"
kv slot_a_version "$(cat $S/slots/A/VERSION 2>/dev/null)"
kv active_version "$(cat $S/current/VERSION 2>/dev/null)"
kv bootstrap_generation "$(cat $S/bootstrap-generation 2>/dev/null)"
kv plugin_link "$(link_of /opt/hmi/data/ro/Plugins/MiniExtensions)"
kv helpers_link "$(link_of /opt/mini-extensions)"
kv updater_conf "$( [ -f /etc/systemd/system/HmiMain3D.service.d/50-entry-store.conf ] && echo present || echo absent)"
kv updater_state "$(state_of $U)"
kv updater_current "$(link_of $U/current)"
kv updater_pending "$(cat $U/pending 2>/dev/null)"
kv updater_trial "$(cat $U/trial 2>/dev/null)"
pid=$(hmi_pid)
kv hmi_pid "$pid"
kv hmi_active "$(systemctl is-active HmiMain3D 2>/dev/null)"
kv plugin_loaded "$( [ -n "$pid" ] && grep -o '/[^ ]*libMiniExtensions\.so' /proc/$pid/maps 2>/dev/null | head -n 1)"
kv android_auto "$(state_of /opt/aa)"
kv wifi_profiles "$(ls $W 2>/dev/null | grep -E '^[0-9a-f]+$' | tr '\n' ',')"
kv wifi_auto "$(ls $W/auto 2>/dev/null | grep -E '^[0-9a-f]+$' | tr '\n' ',')"
"""

BACKUP = r"""
paths=
for p in etc/systemd/system/HmiMain3D.service etc/systemd/system/HmiMain3D.service.d \
         opt/entry-store/.first-install-sums opt/entry-store/current opt/mini-extensions \
         opt/hmi/data/ro/Plugins/MiniExtensions var/local/data/entry-store/updater; do
    if [ -e "/$p" ] || [ -L "/$p" ]; then paths="$paths $p"; fi
done
echo @@listing_begin
head -n 1 /etc/version
grep -E ' / | /opt | /var/local ' /proc/mounts
ls -la /opt /opt/hmi/data/ro/Plugins /opt/entry-store /opt/entry-store/slots /etc/systemd/system/HmiMain3D.service.d 2>&1
echo @@listing_end
if [ -n "$paths" ]; then
    echo @@backup_begin
    (cd / && tar -cf - $paths | gzip -c | openssl base64)
    echo @@backup_end
fi
"""

WIFI_APPLY = r"""
wifi_apply() {
    read -r hex psk mode < "$1" || return 1
    case "$hex" in ''|*[!0-9a-f]*) return 1;; esac
    [ "${#hex}" -le 64 ] && [ $((${#hex} % 2)) -eq 0 ] || return 1
    case "$psk" in ''|*[!0-9a-f]*) return 1;; esac
    [ "${#psk}" -eq 64 ] || return 1
    d=/var/local/data/mini-extensions
    (umask 077; mkdir -p /run/mini-extensions "$d") || return 1
    [ -d "$d" ] && [ ! -L "$d" ] && [ ! -L "$d/$hex" ] && [ ! -L "$d/auto" ] || return 1
    exec 8>/run/mini-extensions/wifi.lock
    flock -w 20 8 || { echo "Wi-Fi helper busy"; return 1; }
    owner=$(stat -c %u:%g "$d")
    (umask 077; printf '%s\n' "$psk" > "$d/.$hex.new") || return 1
    chown "$owner" "$d/.$hex.new" && mv -f "$d/.$hex.new" "$d/$hex" || return 1
    if [ "$mode" = auto ]; then
        (umask 077; mkdir -p "$d/auto") && chown "$owner" "$d/auto" && : > "$d/auto/$hex" && chown "$owner" "$d/auto/$hex" || return 1
    else
        rm -f "$d/auto/$hex"
    fi
    exec 8>&-
    sync
    kv wifi_saved "$hex"
}
"""

# Arguments: mode (check|install), reboot (none|ssh), base-kit sha256, then
# install.sh options. Standard input: a tar with base.tgz, release/* and an
# optional wifi-profile.
INSTALL = r"""
set -eu
umask 077
mode=$1; reboot=$2; base_sha=$3; shift 3
dir=$(mktemp -d /tmp/entry-store-installer.XXXXXX)
cleanup() { cd /; rm -rf "$dir"; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
cd "$dir"
tar -xf -
[ "$(openssl dgst -sha256 base.tgz | awk '{print $NF}')" = "$base_sha" ] || { kv error "Transfer checksum mismatch for the base kit"; exit 3; }
mkdir base
gzip -dc base.tgz | (cd base && tar -xf -)
kit=base/entrynav2-store-base/install.sh
[ -f "$kit" ] && [ -d release ] || { kv error "Incomplete transfer"; exit 3; }
kv staged 1
fail() { kv step_failed "$1"; exit 4; }
kv step_begin check
sh "$kit" check "$dir/release" "$@" || fail check
if [ "$mode" = install ]; then
    kv step_begin install
    sh "$kit" install "$dir/release" "$@" || fail install
    echo "Checking the result"
    sh "$kit" check "$dir/release" "$@" || fail verify
    if [ -f wifi-profile ]; then
        wifi_apply wifi-profile || { kv error "Wi-Fi profile could not be saved"; exit 5; }
    fi
fi
kv step_ok "$mode"
cleanup
trap - EXIT
(set +u +e
""" + STATUS + r"""
)
sync
if [ "$reboot" = ssh ]; then
    kv reboot requested
    /bin/systemctl --no-block reboot
fi
kv done ok
"""

WIFI = r"""
set -eu
umask 077
f=$(mktemp /tmp/entry-store-wifi.XXXXXX)
trap 'rm -f "$f"' EXIT
cat > "$f"
wifi_apply "$f" || { kv error "Wi-Fi profile could not be saved"; exit 5; }
kv done ok
"""

REBOOT = r"""
sync
kv reboot requested
/bin/systemctl --no-block reboot
"""

SYNC = r"""
sync
kv synced 1
"""

# Argument: seconds to wait for the HMI to map the Store plugin.
VERIFY = r"""
limit=${1:-180}
waited=0
while [ "$waited" -lt "$limit" ]; do
    pid=$(hmi_pid)
    if [ -n "$pid" ] && grep -q 'libMiniExtensions\.so' /proc/$pid/maps 2>/dev/null; then break; fi
    sleep 5; waited=$((waited + 5))
done
""" + STATUS

LOGS = STATUS + r"""
echo @@journal_begin
journalctl -b --no-pager -n 400 -u HmiMain3D 2>&1 | tail -n 400
echo '--- Store related, current boot'
journalctl -b --no-pager 2>/dev/null | grep -iE 'entry-store|MiniExtensions|store-update|store-switch' | tail -n 300
echo '--- Store related, previous boot'
journalctl -b -1 --no-pager 2>/dev/null | grep -iE 'entry-store|MiniExtensions|store-update|store-switch' | tail -n 200
echo @@journal_end
echo @@files_begin
grep -E ' / | /opt | /var/local | /tmp ' /proc/mounts
df -k / /opt /tmp /var/local 2>&1
ls -la /opt/entry-store /opt/entry-store/slots /var/local/data/entry-store /var/local/data/entry-store/updater 2>&1
for f in /run/entry-store-*; do [ -f "$f" ] && echo "$f: $(head -c 200 "$f" | tr '\n' ' ')"; done
echo '--- Store updater log, kept across restarts'
for f in /var/local/data/entry-store/updater/store.log.1 /var/local/data/entry-store/updater/store.log; do [ -f "$f" ] && tail -n 200 "$f"; done
echo @@files_end
"""


def build(*parts: str) -> str:
    return "\n".join((COMMON,) + parts)


def status_script(backup: bool = False) -> str:
    return build(STATUS, BACKUP) if backup else build(STATUS)


def install_script() -> str:
    return build(WIFI_APPLY, INSTALL)


def wifi_script() -> str:
    return build(WIFI_APPLY, WIFI)
