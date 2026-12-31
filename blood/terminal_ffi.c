#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <stdint.h>
#ifdef __APPLE__
#include <fcntl.h>
#include <limits.h>
#include <mach/mach.h>
#endif

uint64_t hb_terminal_rss(void) {
#ifdef __APPLE__
    mach_task_basic_info_data_t info;
    mach_msg_type_number_t count = MACH_TASK_BASIC_INFO_COUNT;
    if (task_info(mach_task_self(), MACH_TASK_BASIC_INFO, (task_info_t)&info, &count)
        != KERN_SUCCESS) return 0;
    return info.resident_size;
#else
    FILE *file = fopen("/proc/self/statm", "r");
    if (!file) return 0;
    unsigned long long total, resident;
    int count = fscanf(file, "%llu %llu", &total, &resident);
    fclose(file);
    long size = sysconf(_SC_PAGESIZE);
    return count == 2 && size > 0 ? resident * size : 0;
#endif
}

// Called once before any tool or browser process is created. The resume token
// must never be inherited by children, even outside the terminal frontend.
int hb_terminal_take_token(char *dst, size_t cap) {
    const char *s = getenv("OSC7577_TOKEN");
    size_t n = s ? strlen(s) : 0;
    if (n > cap) n = 0;
    if (n) memcpy(dst, s, n);
    if (unsetenv("OSC7577_TOKEN")) return -1;
    return (int)n;
}

int hb_terminal_journal(int fd, char *dst, size_t cap) {
#ifdef __APPLE__
    char path[PATH_MAX];
    if (fcntl(fd, F_GETPATH, path) < 0) return 0;
    size_t n = strnlen(path, sizeof(path));
    if (n == sizeof(path) || n >= cap) return 0;
    memcpy(dst, path, n);
    return (int)n;
#else
    char path[64];
    snprintf(path, sizeof(path), "/proc/self/fd/%d", fd);
    ssize_t n = readlink(path, dst, cap);
    return n > 0 && (size_t)n < cap ? (int)n : 0;
#endif
}

static volatile sig_atomic_t resumed;
static void on_cont(int sig) { (void)sig; resumed = 1; }

void hb_terminal_watch(void) {
    struct sigaction action = {0};
    action.sa_handler = on_cont;
    action.sa_flags = SA_RESTART;
    sigemptyset(&action.sa_mask);
    sigaction(SIGCONT, &action, NULL);
}

int hb_terminal_continued(void) {
    if (!resumed) return 0;
    resumed = 0;
    return 1;
}
