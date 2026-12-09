// Closed QEMU fixture. Answer the fixture A questions on the test gateway.
#include <arpa/inet.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(void) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(53)};
    inet_pton(AF_INET, "198.51.100.10", &addr.sin_addr);
    if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof(addr)))
        return 1;
    const unsigned char question[] = "\003api\006github\003com\000\000\001\000\001";
    const unsigned char github[] = "\006github\003com\000\000\001\000\001";
    const unsigned char raw[] = "\003raw\021githubusercontent\003com\000\000\001\000\001";
    const unsigned char answer[] = {0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 10, 0, 4, 198, 51, 100, 10};
    for (;;) {
        unsigned char msg[512];
        socklen_t len = sizeof(addr);
        int n = recvfrom(fd, msg, sizeof(msg), 0, (struct sockaddr *)&addr, &len);
        if (!((n == 12 + sizeof(question) - 1 && !memcmp(msg + 12, question, sizeof(question) - 1)) ||
              (n == 12 + sizeof(raw) - 1 && !memcmp(msg + 12, raw, sizeof(raw) - 1)) ||
              (n == 12 + sizeof(github) - 1 && !memcmp(msg + 12, github, sizeof(github) - 1))))
            continue;
        msg[2] = 0x81;
        msg[3] = 0x80;
        msg[7] = 1;
        memcpy(msg + n, answer, sizeof(answer));
        sendto(fd, msg, n + sizeof(answer), 0, (struct sockaddr *)&addr, len);
    }
}
