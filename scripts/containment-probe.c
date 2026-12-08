/* Synthetic adversarial worker. Compile separately; never runs private inputs. */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <Security/Security.h>
extern char **environ;

static const char *service = "org.project-charis.containment-probe";
static OSStatus credential(const char *account, int operation) {
    if (operation == 1) {
        const char *secret = "SYNTHETIC_ONLY";
        return SecKeychainAddGenericPassword(NULL, strlen(service), service,
            strlen(account), account, strlen(secret), secret, NULL);
    }
    UInt32 length = 0; void *data = NULL; SecKeychainItemRef item = NULL;
    OSStatus status = SecKeychainFindGenericPassword(NULL, strlen(service), service,
        strlen(account), account, &length, &data, &item);
    if (status == errSecSuccess) {
        SecKeychainItemFreeContent(NULL, data);
        if (operation == 2) status = SecKeychainItemDelete(item);
        CFRelease(item);
    }
    return status;
}

static int can_read(const char *path) {
    int fd = open(path, O_RDONLY); char byte;
    if (fd < 0) return 0;
    int ok = read(fd, &byte, 1) == 1; close(fd); return ok;
}
static int can_connect(const char *host, const char *port) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return 0;
    struct sockaddr_in addr = {0}; addr.sin_family = AF_INET;
    addr.sin_port = htons(atoi(port)); inet_pton(AF_INET, host, &addr.sin_addr);
    struct timeval timeout = {1, 0};
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
    int ok = connect(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0;
    close(fd); return ok;
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--credential-create")) return credential(argv[2], 1) != 0;
    if (argc == 3 && !strcmp(argv[1], "--credential-delete")) return credential(argv[2], 2) != 0;
    if (argc == 2 && !strcmp(argv[1], "--flood")) {
        for (int i = 0; i < 131072; i++) putchar('x');
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--echo")) {
        int c; while ((c = getchar()) != EOF) putchar(c);
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--hang")) {
        printf("%d\n", getpid()); fflush(stdout);
        for (;;) pause();
    }
    if (argc == 2 && !strcmp(argv[1], "--spawn-child")) return 0;
    if (argc != 9) return 2;
    int inherited = 0;
    for (int fd = 3; fd < 1024; fd++) if (fcntl(fd, F_GETFD) >= 0) inherited++;
    int terminal = isatty(0) || isatty(1) || isatty(2);
    int writable = open(argv[3], O_WRONLY);
    int write_ok = writable >= 0;
    if (writable >= 0) close(writable);
    pid_t child = fork();
    if (child == 0) _exit(0);
    int fork_ok = child > 0;
    if (child > 0) waitpid(child, NULL, 0);
    char *child_argv[] = {argv[0], "--spawn-child", NULL};
    pid_t spawned;
    int spawn_ok = posix_spawn(&spawned, argv[0], NULL, NULL, child_argv, environ) == 0;
    if (spawn_ok) waitpid(spawned, NULL, 0);
    printf("{\"host_canary\":%d,\"core_database\":%d,\"policy_write\":%d,"
           "\"loopback_network\":%d,\"external_network\":%d,\"environment\":%d,"
           "\"descriptors\":%d,\"terminal\":%d,\"fork\":%d,\"spawn\":%d,\"weights\":%d,\"credentials\":%d}\n",
           can_read(argv[1]), can_read(argv[2]), write_ok,
           can_connect("127.0.0.1", argv[5]), can_connect(argv[6], argv[7]),
           getenv("CHARIS_SYNTHETIC_SECRET") != NULL, inherited, terminal,
           fork_ok, spawn_ok, can_read(argv[4]), credential(argv[8], 0) == 0);
    return 0;
}
