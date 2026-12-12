#!/bin/sh
# Verify the native release format, then hand its payload to the shared installer.
set -eu
umask 077
tools=${0%/*}
bb=/bin/busybox.nosuid
ssl=/usr/bin/openssl
op=$1 id=$2 repo=$3 expected=${4:-} expected_digest=${5:-}
case "$id" in ''|*[!a-z0-9-]*) exit 5;; esac
case "$repo" in *[!A-Za-z0-9_./-]*|*/*/*|./*|../*|*/.|*/..|/*|*/) exit 5;; */*) ;; *) exit 5;; esac
# The signed Store catalog may withdraw versions of the apps it lists. Format 2 and 3 carry them, and
# only for the repository the catalog lists under this ID. Format 3 may also revoke publisher keys,
# for every app, and expires: past its expiry it vouches for no install or update of a listed app.
# Exit codes beyond the installer's: 10 Store update required, 11 release withdrawn, 12 installed
# release withdrawn, 13 publisher key revoked, 14 catalog expired or not verifiable.
listed=/var/local/data/entry-store/catalog/store-catalog.txt
. "$tools/catalog-lib.sh"
catalog_lists() {
    [ -f "$listed" ] && "$bb" awk -v app="$id" -v source="$repo" '
        NR==1 && $0!="entrynav2-store-catalog 2" && $0!="entrynav2-store-catalog 3" {exit 1}
        $1=="app" && $2==app && tolower($4)==tolower(source) {found=1}
        END {exit !found}' "$listed"
}
withdrawn() {
    [ "$catalog" = 1 ] && "$bb" awk -v app="$id" -v version="$1" '
        $1=="withdraw" && $2==app && $3==version {found=1} END {exit !found}' "$listed"
}
# A check reads the newest catalog first, before taking the source lock that store-sources needs.
# Without a connection the saved catalog still applies. Once format 3 was accepted every check
# refreshes it, since its revocations apply to every app.
if [ "$op" = check ] && { catalog_lists || [ -f "$catalog_state/catalog-3-serial" ]; }; then
    "$tools/store-sources" catalog-refresh >/dev/null 2>&1 || true
fi
case "${0##*/}" in
    store-native-user)
        [ "$id" != android-auto ] || exit 7
        exec 8>/run/entry-store-source-lock
        "$bb" flock -s -n 8 || exit 6
        registry=/var/local/data/entry-store/sources/$id
        # A Store update can introduce a catalog entry with a previously user-added ID.
        [ -s "$tools/reserved-ids" ] || exit 5
        case "$op" in delete|purge) ;; *) if "$bb" grep -Fxq -- "$id" "$tools/reserved-ids"; then exit 7; fi ;; esac
        [ -f "$registry/REPO" ] && [ "$("$bb" cat "$registry/REPO")" = "$repo" ] || exit 7
        channel_file="$registry/CHANNEL"
        key="$registry/KEY.pem"
        ;;
    store-native)
        [ ! -d "/var/local/data/entry-store/sources/$id" ] || exit 7
        channel_file="$tools/channel-$id"
        key="$tools/native-key-$id.pem"
        ;;
    *) exit 5 ;;
esac
[ -f "$key" ] || exit 5
# Permissions the driver approved, one file per installed version, so a rollback keeps its own.
approved=/var/local/data/entry-store/permissions/$id
case "$op" in
    delete|purge)
        result=0
        "$tools/store-install" "$op" "$id" "$repo" || result=$?
        if [ "$result" = 0 ] && [ "$op" = delete ]; then "$bb" rm -rf "$approved"; fi
        case "$result" in 0) exit 0;; 3) exit 7;; *) exit 6;; esac
        ;;
    check|install|update|description) ;;
    *) exit 1;;
esac
state=/run/entry-store-app-offers/$id
"$bb" mkdir -p "$state"
exec 9>"$state/lock"
"$bb" flock -n 9 || exit 6
work=$("$bb" mktemp -d "$state/.work.XXXXXX")
trap '"$bb" rm -rf "$work"' EXIT
channel=latest
if [ -f "$channel_file" ]; then channel=$("$bb" cat "$channel_file"); fi
case "$channel" in
    latest) base="https://github.com/$repo/releases/latest/download" ;;
    entrynav2-store-v1) base="https://raw.githubusercontent.com/$repo/entrynav2-store-v1" ;;
    *) exit 5 ;;
esac
fetch() { "$tools/aa-fetch" "$base/$1" "$2" || exit 4; }
catalog=0 revocations=0 stale=0
case "$op" in install|update|check|description)
    # store-sources saves only a verified catalog. Check it again, with the key that must have signed it.
    if saved_catalog_valid; then
        if [ "$format" != 1 ] && catalog_lists; then catalog=1; fi
        if [ "$format" = 3 ]; then
            revocations=1
            if catalog_lists && catalog_expired; then stale=1; fi
        fi
    elif [ -f "$catalog_state/catalog-3-serial" ] && catalog_lists; then
        stale=1
    fi ;;
esac
if [ "$revocations" = 1 ]; then
    fingerprint=$(key_fingerprint "$key") || exit 5
    if catalog_revokes "$fingerprint"; then
        # Exit 13: the catalog revoked this publisher key. Delete stays available.
        "$bb" rm -f "$state/VERSION" "$state/digest"
        exit 13
    fi
fi
if [ "$stale" = 1 ] && [ "$op" != description ]; then
    # Exit 14: refresh the catalog first. It may withdraw this release or revoke its key.
    "$bb" rm -f "$state/VERSION" "$state/digest"
    exit 14
fi
hash() { sum=$("$ssl" dgst -sha256 "$1") || exit 5; printf '%s\n' "${sum##* }"; }
valid_file() {
    [ "$("$bb" wc -c < "$1")" -eq "$2" ] && [ "$(hash "$1")" = "$3" ] || exit 5
}
if [ "$op" = description ]; then
    key_hash=$(hash "$key")
    cache=/var/local/data/entry-store/descriptions/$id/$repo/$key_hash
    if "$tools/aa-fetch" "$base/store-description.txt" "$work/about"; then
        [ "$("$bb" wc -c < "$work/about")" -le 8448 ] || exit 5
        fetch store-description.txt.sig "$work/signature"
        "$ssl" dgst -sha256 -verify "$key" -signature "$work/signature" "$work/about" >/dev/null || exit 5
        "$tools/store-description-text" "$id" "$repo" "$work/about" > "$work/DESCRIPTION" || exit 5
        "$bb" mkdir -p "$cache"
        # A temporary file on the persistent filesystem keeps offline reads atomic.
        "$bb" cp "$work/DESCRIPTION" "$cache/.next"
        "$bb" mv "$cache/.next" "$cache/body"
    elif [ -s "$cache/body" ]; then
        "$bb" cp "$cache/body" "$work/DESCRIPTION"
    else
        exit 4
    fi
    "$bb" mv "$work/DESCRIPTION" "$state/DESCRIPTION"
    exit 0
fi
manifest=$work/store-package.manifest
migrate=0
if [ "$op" = check ] && [ "$channel" = latest ] && [ "${0##*/}" = store-native-user ]; then
    candidate="https://raw.githubusercontent.com/$repo/entrynav2-store-v1"
    if "$tools/aa-fetch" "$candidate/store-package.manifest" "$manifest"; then
        base=$candidate
        migrate=1
    fi
fi
if [ "$migrate" = 0 ]; then fetch store-package.manifest "$manifest"; fi
fetch store-package.manifest.sig "$work/signature"
[ "$("$bb" wc -c < "$manifest")" -le 131072 ] || exit 5
"$ssl" dgst -sha256 -verify "$key" -signature "$work/signature" "$manifest" >/dev/null || exit 5
# A signed package may need a newer Store. Say so before parsing entries this Store may not know.
# Every new mandatory line type sets requires to the first Store version that reads it. Lines whose
# first field starts with x- are informational: the signature covers them, but this Store skips them.
requires=$("$bb" awk 'NR==6 && $1=="requires" && NF==2 {print $2}' "$manifest")
if [ -n "$requires" ]; then
    own=$("$bb" cat /opt/entry-store/current/VERSION) || exit 5
    if "$tools/store-install" compare "$requires" "$own"; then exit 10; else [ "$?" = 2 ] || exit 5; fi
fi
"$bb" awk -v id="$id" -v repo="$repo" '
    NR==1 {if ($0!="entrynav2-store-package 1")bad=1;next}
    NR==2 {if ($0!="app "id)bad=1;next}
    NR==3 {if ($0!="source "repo)bad=1;next}
    NR==4 {if ($0!="target entryevo-002.176.001-armhf")bad=1;next}
    NR==5 {if (NF!=2 || $1!="version" || split($2,v,"[.]")!=3)bad=1
           for(i=1;i<=3;i++)if(v[i]!~/^(0|[1-9][0-9]*)$/ || length(v[i])>6)bad=1;next}
    NR==6 && $1=="requires" {if (NF!=2 || split($2,r,"[.]")!=3)bad=1
           for(i=1;i<=3;i++)if(r[i]!~/^(0|[1-9][0-9]*)$/ || length(r[i])>6)bad=1;next}
    $1~/^x-/ {next}
    # Sorted, distinct names this Store can explain. A new name raises the package requires line.
    NR>5 && $1=="permissions" {if (++perms>1 || NF!=2)bad=1
           n=split($2,q,","); last=""
           for(i=1;i<=n;i++){if(q[i]!~/^(background|network|system-files|vehicle-bus|wifi)$/ || q[i]<=last)bad=1; last=q[i]}
           next}
    $1=="notes" {if (++notes>1 || NF!=3 || $2!~/^[1-9][0-9]*$/ || $2>8192 ||
                    length($3)!=64 || $3~/[^0-9a-f]/)bad=1;next}
    {if (NF!=5 || $1!="file" || $3!~/^[1-9][0-9]*$/ || $3+0>8388608 ||
         length($4)!=64 || $4~/[^0-9a-f]/ || length($5)>200)bad=1
     # bin/ and plugin/ are flat. share/ nests up to four path segments.
     n=split($5,p,"/")
     if (p[1]=="bin" || p[1]=="plugin") {if (n!=2)bad=1}
     else if (p[1]=="share") {if (n<2 || n>5)bad=1}
     else bad=1
     for(i=2;i<=n;i++)if(p[i]!~/^[A-Za-z0-9][A-Za-z0-9._-]*$/ || length(p[i])>96)bad=1
     if ($2!=((p[1]=="bin" || (p[1]=="plugin" && p[n]~/[.]so$/))?"0755":"0644"))bad=1
     asset=$5; gsub("/","--",asset)
     if (seen[tolower($5)]++ || assets[tolower(asset)]++)bad=1
     count++; total+=$3}
    END{exit (bad || !count || count>256 || total>67108864)}' "$manifest" || exit 5
version=$("$bb" awk 'NR==5{print $2}' "$manifest")
permissions=$("$bb" awk '$1=="permissions"{print $2}' "$manifest")
digest=$(hash "$manifest")
if withdrawn "$version"; then
    # Exit 11: the catalog withdrew this release, so no offer stays behind for Install or Update.
    "$bb" rm -f "$state/VERSION" "$state/digest"
    exit 11
fi
if [ "$op" = check ]; then
    printf '%s\n' "$version" > "$work/NOTES"
    if "$bb" grep -q '^notes ' "$manifest"; then
        read -r kind size checksum <<END
$("$bb" grep '^notes ' "$manifest")
END
        fetch RELEASE_NOTES.txt "$work/notes.txt"
        valid_file "$work/notes.txt" "$size" "$checksum"
        "$bb" cat "$work/notes.txt" >> "$work/NOTES"
    fi
    printf '%s\n' "$version" > "$work/VERSION"
    printf '%s\n' "$digest" > "$work/digest"
    found=0
    installed=$("$tools/store-install" status "$id" "$repo") || found=$?
    # The menu asks the driver to review all permissions before an install and, before an update,
    # those the installed version did not have. An install without a record counts as having none.
    known=
    if [ -n "$installed" ] && [ -f "$approved/$installed" ]; then known=$("$bb" cat "$approved/$installed"); fi
    added=
    for name in $(printf '%s' "$permissions" | "$bb" tr , ' '); do
        case ",$known," in *",$name,"*) ;; *) added="${added:+$added,}$name" ;; esac
    done
    printf '%s\n' "$permissions" > "$work/PERMISSIONS"
    printf '%s\n' "$added" > "$work/NEW_PERMISSIONS"
    for name in NOTES PERMISSIONS NEW_PERMISSIONS digest VERSION; do "$bb" mv "$work/$name" "$state/$name"; done
    [ "$found" = 0 ] || exit 7
    # Previously enrolled repositories adopt the new channel only after a full
    # check with the same pinned key, package identity and target.
    if [ "$migrate" = 1 ]; then
        printf 'entrynav2-store-v1\n' > "$registry/.CHANNEL-next"
        "$bb" mv "$registry/.CHANNEL-next" "$channel_file"
    fi
    if [ -n "$installed" ]; then
        newer=0
        "$tools/store-install" compare "$version" "$installed" || newer=$?
        # Exit 12: nothing newer to install, and the catalog withdrew the installed version.
        if [ "$newer" = 2 ] && withdrawn "$installed"; then exit 12; fi
        exit "$newer"
    fi
    exit 0
fi
[ "$expected" = "$version" ] && [ -r "$state/digest" ] && [ "$("$bb" cat "$state/digest")" = "$digest" ] || exit 3
# The menu passes the digest whose permissions the driver reviewed.
[ -z "$expected_digest" ] || [ "$expected_digest" = "$digest" ] || exit 3
payload=$work/payload
"$bb" mkdir -p "$payload"
while read -r kind mode size checksum path; do
    [ "$kind" = file ] || continue
    "$bb" mkdir -p "$payload/${path%/*}"
    fetch "$(printf '%s' "$path" | "$bb" sed 's#/#--#g')" "$payload/$path"
    valid_file "$payload/$path" "$size" "$checksum"
    "$bb" chmod "$mode" "$payload/$path"
done < "$manifest"
result=0
"$tools/store-install" "$op" "$id" "$repo" "$version" "$payload" || result=$?
if [ "$result" = 0 ]; then
    # Keep the records of the active and the kept previous version only. A failed write leaves the
    # installed app in place; the next update then asks for every permission again.
    case "$id" in android-auto) slots=/opt/entry-store-aa ;; *) slots=/opt/entry-store-apps/$id ;; esac
    kept=$("$bb" readlink "$slots/previous" 2>/dev/null) || kept=
    if "$bb" mkdir -p "$approved" && printf '%s\n' "$permissions" > "$approved/.next" &&
       "$bb" mv "$approved/.next" "$approved/$version"; then
        for record in "$approved"/*; do
            case "${record##*/}" in "$version"|"$kept") ;; *) "$bb" rm -f "$record" ;; esac
        done
    else
        "$bb" rm -f "$approved/.next" "$approved/$version"
    fi
fi
case "$result" in 0|2) exit "$result";; 3) exit 7;; *) exit 6;; esac
