/* Semantic version order shared by the installer and the iDrive menus.
   Both sides must agree, or the menu could offer an update the installer refuses. */
#ifndef ENTRY_STORE_VERSION_ORDER_H
#define ENTRY_STORE_VERSION_ORDER_H

#include <stddef.h>
#include <string.h>

static inline int version_numeric(const char *s, size_t n) {
    if (!n)
        return 0;
    for (size_t i = 0; i < n; i++)
        if (s[i] < '0' || s[i] > '9')
            return 0;
    return 1;
}

static inline int version_token_cmp(const char *a, size_t n, const char *b, size_t m) {
    int an = version_numeric(a, n), bn = version_numeric(b, m);
    if (an != bn)
        return an ? -1 : 1;
    if (an && n != m)
        return n > m ? 1 : -1;
    int c = memcmp(a, b, n < m ? n : m);
    return c ? c : n > m ? 1 : n < m ? -1 : 0;
}

/* Compares two versions that passed the installer's validation: MAJOR.MINOR.PATCH, an optional
   pre-release that sorts below its release, and build metadata that does not count. */
static inline int version_compare(const char *a, const char *b) {
    for (int i = 0; i < 3; i++) {
        size_t n = strspn(a, "0123456789"), m = strspn(b, "0123456789");
        int c = version_token_cmp(a, n, b, m);
        if (c)
            return c;
        a += n + (i < 2 && a[n] == '.');
        b += m + (i < 2 && b[m] == '.');
    }
    if (*a != '-' || *b != '-')
        return (*b == '-') - (*a == '-');
    do {
        ++a;
        ++b;
        size_t n = strcspn(a, ".+"), m = strcspn(b, ".+");
        int c = version_token_cmp(a, n, b, m);
        if (c)
            return c;
        a += n;
        b += m;
    } while (*a == '.' && *b == '.');
    return (*a == '.') - (*b == '.');
}

#endif
