// Extract the UTF-8 body only after matching its signed app and repository identity.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int readable(const unsigned char *text, size_t size) {
    int visible = 0;
    for (size_t i = 0; i < size;) {
        uint32_t c = text[i++];
        if (c >= 0x80) {
            if (c < 0xc2 || c > 0xf4) return 0;
            unsigned extra = c < 0xe0 ? 1 : c < 0xf0 ? 2 : 3;
            c &= 0x7f >> (extra + 1);
            if (size - i < extra) return 0;
            for (unsigned j = 0; j < extra; ++j) {
                unsigned byte = text[i++];
                if ((byte & 0xc0) != 0x80) return 0;
                c = (c << 6) | (byte & 0x3f);
            }
            if ((extra == 2 && c < 0x800) || (extra == 3 && c < 0x10000) ||
                (c >= 0xd800 && c <= 0xdfff) || c > 0x10ffff) return 0;
        }
        if ((c < 32 && c != '\n' && c != '\t') || (c >= 127 && c <= 159)) return 0;
        if (c > 32) visible = 1;
    }
    return visible;
}

int main(int argc, char **argv) {
    if (argc != 4) return 1;
    char header[256];
    int length = snprintf(header, sizeof(header), "entrynav2-store-description 1\napp %s\nsource %s\n\n",
                          argv[1], argv[2]);
    if (length <= 0 || (size_t)length >= sizeof(header)) return 1;
    FILE *in = fopen(argv[3], "rb");
    if (!in) return 1;
    unsigned char received[sizeof(header)], body[8193];
    int identity = fread(received, 1, length, in) == (size_t)length && !memcmp(received, header, length);
    size_t size = fread(body, 1, sizeof(body), in);
    int ok = identity && !ferror(in) && size < sizeof(body) && readable(body, size);
    fclose(in);
    return !(ok && fwrite(body, 1, size, stdout) == size && !fflush(stdout));
}
