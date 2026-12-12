# Signed Store catalog checks, sourced by store-sources and store-native. Callers set bb and ssl.
# Format 1 and 2 are signed with the Store release key. Format 3 is signed with a catalog key that
# the release key delegates in catalog-key.txt, so the release key stays offline between rotations.
catalog_root=/opt/entry-store/release.pem
catalog_state=/var/local/data/entry-store
saved_catalog=$catalog_state/catalog
catalog_tmp=/run

newer_or_same() { "$bb" awk -v n="$1" -v o="$2" 'BEGIN{exit !(n+0 >= o+0)}'; }

# Print the uppercase SHA-256 fingerprint of a public RSA key's DER encoding.
key_fingerprint() {
    cat_der=$catalog_tmp/entry-store-key.$$.der
    cat_digest=
    if "$ssl" rsa -pubin -in "$1" -pubout -outform DER -out "$cat_der" >/dev/null 2>&1; then
        cat_digest=$("$ssl" dgst -sha256 "$cat_der") || cat_digest=
    fi
    "$bb" rm -f "$cat_der"
    cat_fp=${cat_digest##* }
    case "$cat_fp" in *[!0-9a-fA-F]*) return 1;; esac
    [ "${#cat_fp}" = 64 ] || return 1
    printf '%s\n' "$cat_fp" | "$bb" tr 'a-f' 'A-F'
}

# Accept a canonical catalog-key.txt signed with the release key whose fingerprint matches
# catalog-key.pem in the same directory. Sets $generation.
delegation_valid() {
    for cat_file in catalog-key.txt catalog-key.txt.sig catalog-key.pem; do
        [ -f "$1/$cat_file" ] && [ "$("$bb" wc -c < "$1/$cat_file")" -le 8192 ] || return 1
    done
    "$ssl" dgst -sha256 -verify "$catalog_root" -signature "$1/catalog-key.txt.sig" \
        "$1/catalog-key.txt" >/dev/null 2>&1 || return 1
    generation=$("$bb" awk '
        NR==1 && $0=="entrynav2-store-catalog-key 1" {next}
        NR==2 && /^generation [1-9][0-9]*$/ && length($2)<=10 {g=$2; next}
        NR==3 && /^key [0-9A-F]+$/ && length($2)==64 {next}
        {bad=1}
        END {if (bad || NR!=3) exit 1; print g}' "$1/catalog-key.txt") || return 1
    # The byte count rejects anything awk may have dropped, such as NULs.
    [ "$("$bb" wc -c < "$1/catalog-key.txt")" -eq "$((111 + ${#generation}))" ] || return 1
    cat_delegated=$("$bb" awk 'NR==3{print $2}' "$1/catalog-key.txt")
    [ "$(key_fingerprint "$1/catalog-key.pem")" = "$cat_delegated" ]
}

# Accept only a canonical catalog in a format this Store reads, signed with key $3. Format 1, or 2,
# which adds withdraw lines after the apps, or 3, which adds an expires line after the serial and
# revoke lines at the end. Format 3 must be asked for by name in $2, since only the delegated
# catalog key signs it. Sets $format, $serial and $expires (empty before format 3).
catalog_valid() {
    [ -f "$1" ] && [ -f "$1.sig" ] || return 1
    [ "$("$bb" wc -c < "$1")" -le 65536 ] || return 1
    "$ssl" dgst -sha256 -verify "$3" -signature "$1.sig" "$1" >/dev/null 2>&1 || return 1
    cat_check=$catalog_tmp/entry-store-catalog-check.$$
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
        NR==1 {if (($0!="entrynav2-store-catalog 1" && $0!="entrynav2-store-catalog 2" &&
                    $0!="entrynav2-store-catalog 3") || (want=="" && $2=="3") || (want!="" && $2!=want)) bad=1
               fmt=$2; print; next}
        NR==2 {if (NF!=2 || $1!="serial" || $2!~/^[1-9][0-9]*$/ || length($2)>10) bad=1
               print "serial " $2; next}
        NR==3 && fmt=="3" {if (NF!=2 || $1!="expires" || $2!~/^[1-9][0-9]*$/ || length($2)>11) bad=1
               print "expires " $2; next}
        # revoke <fingerprint>: format 3, last, sorted and distinct, never a key pinned for an app.
        $1=="revoke" {
            if (fmt!="3" || NF!=2 || $2!~/^[0-9A-F]+$/ || length($2)!=64 || pinned[$2]) bad=1
            if (revoked && ($2 "") <= (lastkey "")) bad=1
            lastkey=$2; revoked++
            print $1 " " $2
            next
        }
        # withdraw <id> <version>: format 2 or 3, after all apps, for a listed app, ordered by ID and version.
        $1=="withdraw" {
            n=split($3, v, ".")
            if ((fmt!="2" && fmt!="3") || NF!=3 || !seen[$2] || n!=3 || revoked) bad=1
            for (i=1; i<=3; i++) if (v[i]!~/^(0|[1-9][0-9]*)$/ || length(v[i])>6) bad=1
            if (withdrawn && ($2<last || ($2==last && !later()))) bad=1
            last=$2; l[1]=v[1]; l[2]=v[2]; l[3]=v[3]; withdrawn++
            print $1 " " $2 " " $3
            next
        }
        {
            if (withdrawn || revoked) bad=1
            prefix = "app " $2 " " $3 " " $4 " "
            name = substr($0, length(prefix) + 1)
            if ($1!="app" || $2!~/^[a-z][a-z0-9-]*$/ || length($2)>48 ||
                $2=="android-auto" || $2=="entryaad" || $2=="miniextensions" ||
                $3!~/^[0-9A-F]+$/ || length($3)!=64 || badrepo($4) ||
                name!~/^[A-Za-z0-9][A-Za-z0-9 ._()-]*$/ || name~/ $/ || length(name)>40 ||
                seen[$2]++ || repos[tolower($4)]++) bad=1
            pinned[$3]=1
            print prefix name
            count++
        }
        END {exit (bad || NR<2 || (fmt=="3" && NR<3) || count>256 || withdrawn>count*64 || revoked>256)}' \
        "$1" > "$cat_check" || { "$bb" rm -f "$cat_check"; return 1; }
    # Reject bytes awk may have dropped, such as NULs, or irregular spacing.
    if ! "$bb" cmp "$1" "$cat_check" >/dev/null; then "$bb" rm -f "$cat_check"; return 1; fi
    "$bb" rm -f "$cat_check"
    format=$("$bb" awk 'NR==1{print $2}' "$1")
    serial=$("$bb" awk 'NR==2{print $2}' "$1")
    expires=
    if [ "$format" = 3 ]; then expires=$("$bb" awk 'NR==3{print $2}' "$1"); fi
}

# Verify the catalog this head unit saved last, with the key that must have signed it.
saved_catalog_valid() {
    [ -f "$saved_catalog/store-catalog.txt" ] || return 1
    if [ "$("$bb" head -n 1 "$saved_catalog/store-catalog.txt")" = "entrynav2-store-catalog 3" ]; then
        delegation_valid "$saved_catalog" || return 1
        cat_known=0
        if [ -f "$catalog_state/catalog-key-generation" ]; then
            cat_known=$("$bb" cat "$catalog_state/catalog-key-generation") || return 1
        fi
        case "$cat_known" in ''|*[!0-9]*) return 1;; esac
        newer_or_same "$generation" "$cat_known" || return 1
        catalog_valid "$saved_catalog/store-catalog.txt" 3 "$saved_catalog/catalog-key.pem"
    else
        # Once a format 3 catalog was accepted, an older format no longer counts.
        [ ! -f "$catalog_state/catalog-3-serial" ] || return 1
        catalog_valid "$saved_catalog/store-catalog.txt" "" "$catalog_root"
    fi
}

# After saved_catalog_valid: whether the saved format 3 catalog revokes publisher key fingerprint $1.
catalog_revokes() {
    [ "$format" = 3 ] && [ -n "$1" ] && "$bb" grep -Fxq "revoke $1" "$saved_catalog/store-catalog.txt"
}

# After saved_catalog_valid: whether the saved format 3 catalog is past its expiry on this clock.
catalog_expired() {
    [ "$format" = 3 ] || return 1
    cat_now=$("$bb" date +%s) || return 0
    "$bb" awk -v n="$cat_now" -v e="$expires" 'BEGIN{exit !(n+0 > e+0)}'
}
