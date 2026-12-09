#!/bin/sh
# Discover a release, then pin its publisher key after confirmation in iDrive
# or after matching the key fingerprint listed in the signed Store catalog.
set -eu
umask 077
export LC_ALL=C
bb=/bin/busybox.nosuid
ssl=/usr/bin/openssl
tools=${0%/*}
state=/var/local/data/entry-store
sources=$state/sources
catalog=$state/catalog
preview=/run/entry-store-source-preview
# The catalog shares the Store's trust root, which lives outside the update slots.
catalog_key=/opt/entry-store/release.pem
check=/run/entry-store-catalog-check
op=${1:-}
case "$op" in
    discover) [ "$#" = 2 ] ;;
    trust) [ "$#" = 3 ] ;;
    catalog-refresh) [ "$#" = 1 ] ;;
    catalog-add) [ "$#" = 2 ] ;;
    *) false ;;
esac || exit 5

fold() { printf '%s' "$1" | "$bb" tr 'A-Z' 'a-z'; }
use_repository() {
    input=$1
    case "$input" in *[!A-Za-z0-9_./-]*|*/*/*|./*|../*|*/.|*/..|/*|*/) return 1;; */*) ;; *) return 1;; esac
    owner=${input%/*}
    project=${input#*/}
    case "$owner:$project" in [a-zA-Z0-9]*:[a-zA-Z0-9]*) ;; *) return 1;; esac
    [ "${#owner}" -le 39 ] && [ "${#project}" -le 100 ] || return 1
    requested=$(fold "$input")
}
case "$op" in
    discover|trust) use_repository "$2" || exit 5 ;;
    catalog-add) case "$2" in ''|*[!a-z0-9-]*) exit 5;; esac ;;
esac

exec 9>/run/entry-store-source-lock
"$bb" flock -n 9 || exit 6
"$bb" mkdir -p "$sources" || exit 6
[ -s "$tools/reserved-ids" ] && [ -s "$tools/reserved-repos" ] || exit 6

available() {
    case "$id" in android-auto|entryaad|miniextensions) return 1;; esac
    if "$bb" grep -Fxq "$id" "$tools/reserved-ids"; then return 1; else [ "$?" = 1 ] || return 1; fi
    if "$bb" grep -Fxq "$requested" "$tools/reserved-repos"; then return 1; else [ "$?" = 1 ] || return 1; fi
    [ ! -e "$sources/$id" ] || return 1
    installed=$("$tools/store-install" status "$id" "$canonical") || return 1
    [ -z "$installed" ] || return 1
    for entry in "$sources"/*; do
        [ -d "$entry" ] || continue
        saved=$("$bb" cat "$entry/REPO") || return 1
        [ "$(fold "$saved")" != "$requested" ] || return 1
    done
}

discover() {
    "$bb" rm -rf "$preview"
    work=$("$bb" mktemp -d /run/entry-store-source.XXXXXX) || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    channel=entrynav2-store-v1
    base=https://raw.githubusercontent.com/$input/$channel
    if ! "$tools/aa-fetch" "$base/store-source.txt" "$work/store-source.txt"; then
        channel=latest
        base=https://github.com/$input/releases/latest/download
        "$tools/aa-fetch" "$base/store-source.txt" "$work/store-source.txt" || exit 4
    fi
    printf '%s\n' "$channel" > "$work/CHANNEL"
    [ "$("$bb" wc -c < "$work/store-source.txt")" -le 8192 ] || exit 5
    for asset in store-source-key.pem store-source.txt.sig; do
        "$tools/aa-fetch" "$base/$asset" "$work/$asset" || exit 4
        [ "$("$bb" wc -c < "$work/$asset")" -le 8192 ] || exit 5
    done
    descriptor=$work/store-source.txt
    "$ssl" rsa -pubin -in "$work/store-source-key.pem" -pubout -out "$work/KEY.pem" || exit 5
    "$ssl" dgst -sha256 -verify "$work/KEY.pem" -signature "$work/store-source.txt.sig" "$descriptor" || exit 5
    "$bb" awk -v repo="$requested" '
        NR==1 && $0=="entrynav2-store-source 1" {next}
        NR==2 && /^app [a-z][a-z0-9-]*$/ && length(substr($0,5))<=48 {next}
        NR==3 && /^name [a-zA-Z0-9][a-zA-Z0-9 ._()-]*$/ && length(substr($0,6))<=40 {next}
        NR==4 && tolower($0)=="source "repo {next}
        {bad=1}
        END {exit (bad || NR!=4)}' "$descriptor" || exit 5
    "$bb" awk 'NR==2{print substr($0,5)}' "$descriptor" > "$work/ID"
    "$bb" awk 'NR==3{print substr($0,6)}' "$descriptor" > "$work/NAME"
    "$bb" awk 'NR==4{print substr($0,8)}' "$descriptor" > "$work/REPO"
    id=$("$bb" cat "$work/ID")
    canonical=$("$bb" cat "$work/REPO")
    name=$("$bb" cat "$work/NAME")
    # Compare canonical bytes as well: awk implementations can omit embedded NULs.
    printf 'entrynav2-store-source 1\napp %s\nname %s\nsource %s\n' "$id" "$name" "$canonical" > "$work/canonical"
    "$bb" cmp "$descriptor" "$work/canonical" >/dev/null || exit 5
    available || exit 7
    "$ssl" rsa -pubin -in "$work/KEY.pem" -pubout -outform DER -out "$work/key.der" || exit 5
    digest=$("$ssl" dgst -sha256 "$work/key.der") || exit 5
    fingerprint=${digest##* }
    case "$fingerprint" in *[!0-9a-fA-F]*) exit 5;; esac
    [ "${#fingerprint}" = 64 ] || exit 5
    printf '%s\n' "$fingerprint" | "$bb" tr 'a-f' 'A-F' > "$work/FINGERPRINT"
    "$bb" mv "$work" "$preview" || exit 6
}

trust() {
    [ -d "$preview" ] && [ "$1" = "$("$bb" cat "$preview/FINGERPRINT")" ] || exit 5
    canonical=$("$bb" cat "$preview/REPO") || exit 5
    [ "$(fold "$canonical")" = "$requested" ] || exit 5
    id=$("$bb" cat "$preview/ID") || exit 5
    available || exit 7
    # Rename on the same persistent filesystem makes incomplete enrollment invisible.
    work=$("$bb" mktemp -d "$sources/.new.XXXXXX") || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    for field in NAME REPO FINGERPRINT KEY.pem CHANNEL; do
        "$bb" cp "$preview/$field" "$work/$field" || exit 6
    done
    "$bb" mv "$work" "$sources/$id" || exit 6
    "$bb" sync
    "$bb" rm -rf "$preview"
}

# Accept only a canonical, Store-signed catalog file in a format this Store reads: 1, or 2, which
# adds withdraw lines after the apps. A second argument requires one format. Sets $serial and $format.
catalog_valid() {
    [ -f "$1" ] && [ -f "$1.sig" ] || return 1
    [ "$("$bb" wc -c < "$1")" -le 65536 ] || return 1
    "$ssl" dgst -sha256 -verify "$catalog_key" -signature "$1.sig" "$1" >/dev/null || return 1
    "$bb" awk -v want="${2:-}" '
        # Whether version v follows the previous withdraw line version l.
        function later(  i) {
            for (i=1; i<=3; i++) if (v[i]+0 != l[i]+0) return v[i]+0 > l[i]+0
            return 0
        }
        function badrepo(r,  p) {
            if (split(r, p, "/") != 2) return 1
            if (p[1] !~ /^[A-Za-z0-9][A-Za-z0-9_.-]*$/ || length(p[1]) > 39) return 1
            return p[2] !~ /^[A-Za-z0-9][A-Za-z0-9_.-]*$/ || length(p[2]) > 100
        }
        NR==1 {if (($0!="entrynav2-store-catalog 1" && $0!="entrynav2-store-catalog 2") ||
                   (want!="" && $2!=want)) bad=1
               fmt=$2; print; next}
        NR==2 {if (NF!=2 || $1!="serial" || $2!~/^[1-9][0-9]*$/ || length($2)>10) bad=1
               print "serial " $2; next}
        # withdraw <id> <version>: format 2, after all apps, for a listed app, ordered by ID and version.
        $1=="withdraw" {
            n=split($3, v, ".")
            if (fmt!="2" || NF!=3 || !seen[$2] || n!=3) bad=1
            for (i=1; i<=3; i++) if (v[i]!~/^(0|[1-9][0-9]*)$/ || length(v[i])>6) bad=1
            if (withdrawn && ($2<last || ($2==last && !later()))) bad=1
            last=$2; l[1]=v[1]; l[2]=v[2]; l[3]=v[3]; withdrawn++
            print $1 " " $2 " " $3
            next
        }
        {
            if (withdrawn) bad=1
            prefix = "app " $2 " " $3 " " $4 " "
            name = substr($0, length(prefix) + 1)
            if ($1!="app" || $2!~/^[a-z][a-z0-9-]*$/ || length($2)>48 ||
                $2=="android-auto" || $2=="entryaad" || $2=="miniextensions" ||
                $3!~/^[0-9A-F]+$/ || length($3)!=64 || badrepo($4) ||
                name!~/^[A-Za-z0-9][A-Za-z0-9 ._()-]*$/ || name~/ $/ || length(name)>40 ||
                seen[$2]++ || repos[tolower($4)]++) bad=1
            print prefix name
            count++
        }
        END {exit (bad || NR<2 || count>256 || withdrawn>count*64)}' "$1" > "$check" || return 1
    # Reject bytes awk may have dropped, such as NULs, or irregular spacing.
    "$bb" cmp "$1" "$check" >/dev/null || return 1
    format=$("$bb" awk 'NR==1{print $2}' "$1")
    serial=$("$bb" awk 'NR==2{print $2}' "$1")
}

newer_or_same() { "$bb" awk -v n="$1" -v o="$2" 'BEGIN{exit !(n+0 >= o+0)}'; }

if [ "$op" = catalog-refresh ]; then
    url=$("$bb" cat "$tools/catalog-url") || exit 5
    case "$url" in *[!A-Za-z0-9_./:-]*) exit 5;; https://raw.githubusercontent.com/*/*/*) ;; *) exit 5;; esac
    work=$("$bb" mktemp -d /run/entry-store-catalog.XXXXXX) || exit 6
    trap '"$bb" rm -rf "$work"' EXIT
    # Prefer format 2. Fall back to format 1 only until this head unit has accepted format 2, so a
    # missing newer file cannot bring back a catalog without the lines only format 2 carries.
    version=2
    name=store-catalog-2.txt
    if ! "$tools/aa-fetch" "$url/$name" "$work/$name"; then
        [ ! -f "$state/catalog-2-serial" ] || exit 4
        version=1
        name=store-catalog.txt
        "$tools/aa-fetch" "$url/$name" "$work/$name" || exit 4
    fi
    "$tools/aa-fetch" "$url/$name.sig" "$work/$name.sig" || exit 4
    catalog_valid "$work/$name" "$version" || exit 5
    fresh=$serial
    # Each format keeps its own serial. Format 1 keeps the file name older Stores use.
    serial_file=$state/catalog-serial
    [ "$version" = 1 ] || serial_file=$state/catalog-$version-serial
    saved=0
    if [ -f "$serial_file" ]; then saved=$("$bb" cat "$serial_file") || exit 6; fi
    case "$saved" in ''|*[!0-9]*) exit 6;; esac
    # Never return to an older signed catalog, which could re-list a withdrawn key.
    newer_or_same "$fresh" "$saved" || exit 8
    if [ "$fresh" = "$saved" ] && catalog_valid "$catalog/store-catalog.txt" "$version"; then
        "$bb" cmp "$work/$name" "$catalog/store-catalog.txt" >/dev/null || exit 5
        exit 0
    fi
    "$bb" mkdir -p "$catalog" || exit 6
    printf '%s\n' "$fresh" > "$state/.catalog-serial-next" || exit 6
    "$bb" mv "$state/.catalog-serial-next" "$serial_file" || exit 6
    # iDrive lists the saved catalog under one name, whichever format it holds.
    for suffix in '' .sig; do
        "$bb" cp "$work/$name$suffix" "$catalog/.store-catalog.txt$suffix-next" || exit 6
        "$bb" mv "$catalog/.store-catalog.txt$suffix-next" "$catalog/store-catalog.txt$suffix" || exit 6
    done
    "$bb" sync
    exit 0
fi

if [ "$op" = catalog-add ]; then
    wanted=$2
    catalog_valid "$catalog/store-catalog.txt" || exit 5
    entry=$("$bb" awk -v id="$wanted" 'NR>2 && $1=="app" && $2==id {print $3 " " $4}' "$catalog/store-catalog.txt")
    [ -n "$entry" ] || exit 5
    pinned=${entry%% *}
    use_repository "${entry#* }" || exit 5
    discover
    # The catalog vouches for this key, which replaces the manual comparison.
    if [ "$("$bb" cat "$preview/ID")" != "$wanted" ] ||
       [ "$("$bb" cat "$preview/FINGERPRINT")" != "$pinned" ]; then
        "$bb" rm -rf "$preview"
        exit 9
    fi
    trust "$pinned"
    exit 0
fi

if [ "$op" = discover ]; then
    discover
    exit 0
fi
trust "$3"
