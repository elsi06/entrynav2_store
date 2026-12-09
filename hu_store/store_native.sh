#!/bin/sh
# Verify the native release format, then hand its payload to the shared installer.
set -eu
umask 077
tools=${0%/*}
bb=/bin/busybox.nosuid
ssl=/usr/bin/openssl
op=$1 id=$2 repo=$3 expected=${4:-}
case "$id" in ''|*[!a-z0-9-]*) exit 5;; esac
case "$repo" in *[!A-Za-z0-9_./-]*|*/*/*|./*|../*|*/.|*/..|/*|*/) exit 5;; */*) ;; *) exit 5;; esac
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
case "$op" in
    delete|purge)
        result=0
        "$tools/store-install" "$op" "$id" "$repo" || result=$?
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
digest=$(hash "$manifest")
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
    for name in NOTES digest VERSION; do "$bb" mv "$work/$name" "$state/$name"; done
    installed=$("$tools/store-install" status "$id" "$repo") || exit 7
    # Previously enrolled repositories adopt the new channel only after a full
    # check with the same pinned key, package identity and target.
    if [ "$migrate" = 1 ]; then
        printf 'entrynav2-store-v1\n' > "$registry/.CHANNEL-next"
        "$bb" mv "$registry/.CHANNEL-next" "$channel_file"
    fi
    if [ -n "$installed" ]; then
        "$tools/store-install" compare "$version" "$installed" || exit $?
    fi
    exit 0
fi
[ "$expected" = "$version" ] && [ -r "$state/digest" ] && [ "$("$bb" cat "$state/digest")" = "$digest" ] || exit 3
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
case "$result" in 0|2) exit "$result";; 3) exit 7;; *) exit 6;; esac
