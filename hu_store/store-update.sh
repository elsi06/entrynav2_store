#!/bin/sh
# Stable bootstrap outside both updatable slots, for the EntryEvo lab image.
set -eu
root=/opt/entry-store
bb=/bin/busybox.nosuid
openssl=/usr/bin/openssl
real=/opt/hmi/bin/store-original/HmiMain3D
state=$root
vehicle=/var/local/data/entry-store/updater
if [ "$(readlink "$state/current")" = "$vehicle/current" ]; then state=$vehicle; fi
slots=$root/slots
files="VERSION libMiniExtensions.so MiniExtensions.manifest MiniExtensions.xml MiniExtensions_ALL_Texts.zip MiniExtensions_ALL_Images.zip LICENSE.md NOTICE"

journal=$vehicle/store.log
# A line kept on the vehicle's data partition, so a rollback can still be explained after later
# restarts. The plugin adds its own lines (loaded, Apps opened) to the same file.
note() {
    [ -d "$vehicle" ] && [ ! -L "$journal" ] || return 0
    size=0
    if [ -f "$journal" ]; then size=$("$bb" wc -c < "$journal") || size=0; fi
    if [ "$size" -gt 65536 ]; then "$bb" mv -f "$journal" "$journal.1" 2>/dev/null || :; fi
    printf '%s updater %s\n' "$("$bb" date '+%Y-%m-%d %H:%M:%S' 2>/dev/null)" "$*" >>"$journal" 2>/dev/null || :
}
# The boot history: this start's file in /run, and the kept file.
log() {
    printf '%s\n' "$*" >>/run/entry-store-boot.log 2>/dev/null || :
    note "$*"
}

slot_version() { "$bb" cat "$slots/$1/VERSION" 2>/dev/null || echo "?"; }

current_slot() {
    case "$("$bb" readlink "$state/current")" in
        slots/A) echo A ;;
        slots/B) echo B ;;
        *) return 1 ;;
    esac
}

# A record contains the prior good slot followed by its staged replacement.
read_record() {
    read -r prior candidate < "$1" || return 1
    case "$prior:$candidate" in A:B|B:A) return 0 ;; *) return 1 ;; esac
}

stop_candidate() {
    if kill -0 "$child" 2>/dev/null; then
        kill "$child" 2>/dev/null || :
        for step in 1 2 3 4 5; do
            kill -0 "$child" 2>/dev/null || break
            "$bb" sleep 1
        done
        kill -KILL "$child" 2>/dev/null || :
    fi
    wait "$child" 2>/dev/null || :
}

rollback() {
    note "trial $(slot_version "$candidate") failed: $1"
    "$root/store-switch" "$prior"
    "$bb" rm -f "$state/trial"
    "$bb" sync
    log "rollback $("$bb" cat "$slots/$prior/VERSION")"
}

boot() {
    # An interrupted trial is never promoted on the following boot.
    if [ -f "$state/trial" ]; then
        read_record "$state/trial" && rollback "restarted before it was confirmed"
        exec "$real" "$@"
    fi
    [ -f "$state/pending" ] || exec "$real" "$@"
    read_record "$state/pending" || exec "$real" "$@"
    [ "$(current_slot)" = "$prior" ] || exec "$real" "$@"
    "$bb" mv "$state/pending" "$state/trial"
    "$bb" sync
    if ! "$root/store-switch" "$candidate"; then
        rollback "slot switch failed"
        exec "$real" "$@"
    fi
    log "trial $("$bb" cat "$slots/$candidate/VERSION")"
    dlt=/run/dlt-receive.log
    offset=0
    if [ -f "$dlt" ]; then offset=$("$bb" wc -c < "$dlt"); fi
    "$real" "$@" &
    child=$!
    trap 'stop_candidate; exit 143' TERM INT
    # Require a fresh OEM integration result AND the matching mapped binary.
    # The receiver is started before the HMI by the emulator.
    rounds=0
    while [ "$rounds" -lt 150 ] && kill -0 "$child" 2>/dev/null; do
        if "$bb" grep -Fq "$slots/$candidate/libMiniExtensions.so" "/proc/$child/maps" 2>/dev/null &&
           "$bb" tail -c "+$((offset+1))" "$dlt" 2>/dev/null |
           "$bb" grep -E "integratePluginApplication\(UUID: 'MiniExtensions', Name: 'MiniExtensions', Id: [0-9]+\) finished, bSuccessful: true" >/dev/null; then
            "$bb" sleep 2
            kill -0 "$child" 2>/dev/null || break
            "$bb" rm -f "$state/trial"
            "$bb" sync
            log "confirmed $("$bb" cat "$slots/$candidate/VERSION")"
            wait "$child"
            exit $?
        fi
        rounds=$((rounds+1))
        "$bb" sleep 1
    done
    if kill -0 "$child" 2>/dev/null; then reason="no successful plugin integration within 150 s"
    else reason="iDrive exited after $rounds s"; fi
    stop_candidate
    trap - TERM INT
    rollback "$reason"
    exec "$real" "$@"
}

fetch() {
    "$root/store-fetch" "$1" "$work/$1"
    [ -f "$work/$1" ] && [ ! -L "$work/$1" ]
}

check_file() {
    # This list is signed, but filenames still must match this bootstrap ABI.
    name=$1
    digest=$("$bb" awk -v n="$name" '$2 == n && NF == 2 {print $1}' "$work/MANIFEST")
    case "$digest" in ''|*[!0-9a-f]*) return 1 ;; esac
    [ "${#digest}" -eq 64 ] || return 1
    sum=$("$openssl" dgst -sha256 "$work/$name") || return 1
    [ "${sum##* }" = "$digest" ]
}

validate_notes() {
    note_size=$("$bb" wc -c < "$work/RELEASE_NOTES.txt")
    [ "$note_size" -gt 0 ] && [ "$note_size" -le 8192 ] || return 1
    # This firmware has no iconv. Validate scalar UTF-8, rejecting overlong
    # sequences, surrogates and controls other than tab and LF.
    "$bb" od -b -v "$work/RELEASE_NOTES.txt" | "$bb" awk '
      {for(i=2;i<=NF;i++){
        b=64*substr($i,1,1)+8*substr($i,2,1)+substr($i,3,1)
        if(left){if(b<lo || b>hi)bad=1; left--; lo=128; hi=191; continue}
        if(b==9 || b==10 || b==32)continue
        content=1; lo=128; hi=191
        if(b>=33 && b<=126)continue
        if(b>=194 && b<=223){left=1;if(b==194)lo=160}
        else if(b>=224 && b<=239){left=2;if(b==224)lo=160;if(b==237)hi=159}
        else if(b>=240 && b<=244){left=3;if(b==240)lo=144;if(b==244)hi=143}
        else bad=1
      }}
      END{exit (bad || left || !content)}'
}

# Only a verified release reaches the executable Store directory. The download
# and all pointers stay on the noexec data partition; the active slot stays live.
install_vehicle_slot() (
    [ "$(readlink "$state/slots")" = "$slots" ] && [ -d "$slots" ] && [ ! -L "$slots" ]
    mode=$("$bb" awk '$2=="/" && $3=="ext4" {split($4,a,",");print a[1]}' /proc/mounts)
    case "$mode" in ro|rw) ;; *) exit 1;; esac
    incoming=$slots/.stage-$candidate
    finish_write() {
        code=$?
        trap - EXIT HUP INT TERM
        "$bb" rm -rf "$incoming" || code=1
        "$bb" sync
        if [ "$mode" = ro ]; then "$bb" mount -o remount,ro / || code=1; fi
        exit "$code"
    }
    trap finish_write EXIT
    trap 'exit 1' HUP INT TERM
    if [ "$mode" = ro ]; then "$bb" mount -o remount,rw /; fi
    "$bb" rm -rf "$incoming"
    "$bb" mkdir -m 755 "$incoming"
    for name in $files; do
        "$bb" cp -p "$work/$name" "$incoming/$name"
        "$bb" cmp -s "$work/$name" "$incoming/$name"
    done
    "$bb" sync
    "$bb" rm -rf "$slots/$candidate"
    "$bb" mv "$incoming" "$slots/$candidate"
)

update() {
    operation=$1
    umask 077
    exec 9>/run/entry-store-update.lock
    "$bb" flock -n 9 || exit 1
    # The UI compares the notes generation (line one) with the offered version.
    # Clear both on each refresh so failed or withdrawn metadata cannot linger.
    "$bb" rm -f /run/entry-store-available /run/entry-store-notes
    scratch=/run
    [ "$operation" = check ] || scratch=$state
    work=$("$bb" mktemp -d "$scratch/.fetch.XXXXXX")
    trap '"$bb" rm -rf "$work"' EXIT
    fetch MANIFEST
    fetch MANIFEST.sig
    "$openssl" dgst -sha256 -verify "$root/release.pem" -signature "$work/MANIFEST.sig" "$work/MANIFEST" >/dev/null
    "$bb" awk -v names="$files" 'BEGIN {n=split(names,a," ");for(i=1;i<=n;i++)allowed[a[i]]=1}
        NF!=2 || length($1)!=64 || $1~/[^a-f0-9]/ || (!($2 in allowed) && $2!="RELEASE_NOTES.txt") {bad=1}
        {if(seen[$2]++)bad=1}
        END{for (name in allowed)if(!seen[name])bad=1;exit bad}' "$work/MANIFEST"
    fetch VERSION
    check_file VERSION
    [ "$("$bb" awk 'END{print NR}' "$work/VERSION")" = 1 ]
    version=$("$bb" cat "$work/VERSION")
    printf '%s\n' "$version" | "$bb" grep -Eq '^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$'
    [ "$("$bb" wc -c < "$work/VERSION")" -eq "$((${#version}+1))" ]
    if "$bb" awk '$2=="RELEASE_NOTES.txt"{found=1} END{exit !found}' "$work/MANIFEST"; then
        fetch RELEASE_NOTES.txt
        check_file RELEASE_NOTES.txt
        validate_notes
    fi
    {
        printf '%s\n' "$version"
        if [ -f "$work/RELEASE_NOTES.txt" ]; then "$bb" cat "$work/RELEASE_NOTES.txt"; fi
    } > /run/entry-store-notes.new
    "$bb" mv -f /run/entry-store-notes.new /run/entry-store-notes
    printf '%s\n' "$version" > /run/entry-store-available.new
    "$bb" mv -f /run/entry-store-available.new /run/entry-store-available

    prior=$(current_slot)
    installed=$("$bb" cat "$slots/$prior/VERSION")
    "$bb" awk -v n="$version" -v old="$installed" 'BEGIN {
        split(n,a,"[.]"); split(old,b,"[.]");
        for(i=1;i<=3;i++){if(a[i]+0>b[i]+0)exit 0; if(a[i]+0<b[i]+0)exit 1}
        exit 1
    }' || exit 2
    [ "$operation" = stage ] || return 0
    [ ! -e "$state/trial" ]
    case "$prior" in A) candidate=B ;; B) candidate=A ;; esac
    if [ -e "$state/pending" ]; then
        # Never overwrite a slot which is already scheduled for boot.
        read_record "$state/pending"
        [ "$("$bb" cat "$slots/$candidate/VERSION")" = "$version" ]
        return
    fi
    for name in $files; do
        if [ "$name" != VERSION ]; then fetch "$name"; fi
        check_file "$name"
        "$bb" chmod 644 "$work/$name"
    done
    "$bb" chmod 755 "$work" "$work/libMiniExtensions.so"
    "$bb" rm -f "$work/MANIFEST" "$work/MANIFEST.sig" "$work/RELEASE_NOTES.txt"
    # Only the inactive slot may be replaced; pending is the final commit.
    if [ "$state" = "$vehicle" ]; then
        install_vehicle_slot
    else
        "$bb" rm -rf "$slots/$candidate"
        "$bb" mv "$work" "$slots/$candidate"
    fi
    "$bb" sync
    printf '%s %s\n' "$prior" "$candidate" > "$state/.pending-next"
    "$bb" mv "$state/.pending-next" "$state/pending"
    "$bb" sync
}

# This hook runs immediately before the OEM HMI, which remains the service main PID.
# A trial that was never confirmed in the actual Apps menu reverts on the next start.
prepare_vehicle() {
    [ "$state" = "$vehicle" ] || return 0
    exec 9>/run/entry-store-update.lock
    "$bb" flock -n 9 || return 0
    if [ -f "$state/trial" ]; then
        read_record "$state/trial" || return 1
        # The plugin confirms when the driver opens Apps with it loaded; store.log shows
        # whether it was loaded and whether Apps was opened before this start.
        rollback "not confirmed in Apps before this start"
    elif [ -f "$state/pending" ]; then
        read_record "$state/pending" && [ "$(current_slot)" = "$prior" ] || return 1
        "$bb" mv "$state/pending" "$state/trial"
        "$bb" sync
        "$root/store-switch" "$candidate"
        log "trial $("$bb" cat "$slots/$candidate/VERSION")"
    fi
    note "iDrive start, slot $(current_slot || echo ?) version $(slot_version "$(current_slot || echo ?)")"
}

case "${1:-}" in
    prepare-vehicle) prepare_vehicle ;;
    boot) shift; boot "$@" ;;
    stage|check) update "$1" ;;
    *) exit 1 ;;
esac
