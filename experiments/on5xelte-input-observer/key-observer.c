// SPDX-License-Identifier: GPL-2.0-only
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define NBITS (8 * sizeof(unsigned long))
#define KEYWORDS ((KEY_MAX + NBITS) / NBITS)
struct observer {
    int fd, lost;
    unsigned keys, presses, releases, resyncs, drops;
    unsigned long supported[KEYWORDS];
};
static volatile sig_atomic_t stopped;
static const unsigned codes[] = { KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_POWER, KEY_HOMEPAGE };
static const char *names[] = { "VOLUMEUP", "VOLUMEDOWN", "POWER", "HOME" };
static int bit(const unsigned long *b, unsigned n) { return !!(b[n / NBITS] & (1UL << (n % NBITS))); }
static void stop(int signal_number) { (void)signal_number; stopped = 1; }
static int snapshot(struct observer *o)
{
    unsigned long state[KEYWORDS] = {0};
    if (o->fd >= 0 && ioctl(o->fd, EVIOCGKEY(sizeof(state)), state) < 0) {
        perror("KEY_LOG EVIOCGKEY"); return -1;
    }
    for (unsigned i = 0; i < sizeof(codes)/sizeof(codes[0]); i++)
        if (bit(o->supported, codes[i]))
            printf("KEY_STATE %s code=%u %s (snapshot, not an edge)\n", names[i], codes[i], bit(state, codes[i]) ? "pressed" : "released");
    return 0;
}
static int feed(struct observer *o, const struct input_event *e)
{
    if (o->lost) {
        if (e->type == EV_SYN && e->code == SYN_REPORT) {
            if (snapshot(o)) return -1;
            o->lost = 0; o->resyncs++;
            puts("KEY_LOG_RESYNCED after SYN_REPORT");
        }
        return 0;
    }
    if (e->type == EV_SYN && e->code == SYN_DROPPED) {
        o->lost = 1; o->drops++;
        puts("KEY_LOG_SYNC_LOST: discard through next SYN_REPORT; query current keys");
        return 0;
    }
    if (e->type != EV_KEY) return 0;
    for (unsigned i = 0; i < sizeof(codes)/sizeof(codes[0]); i++) {
        if (e->code != codes[i] || !bit(o->supported, codes[i])) continue;
        if (e->value < 0 || e->value > 2) { fputs("KEY_LOG invalid EV_KEY value\n", stderr); return -1; }
        printf("KEY %s code=%u %s time=%lld.%06lld\n", names[i], e->code,
               e->value == 1 ? "pressed" : e->value == 0 ? "released" : "repeat",
               (long long)e->time.tv_sec, (long long)e->time.tv_usec);
        o->keys++; o->presses += e->value == 1; o->releases += e->value == 0;
    }
    return 0;
}
static int send_test(struct observer *o, unsigned type, unsigned code, int value)
{
    struct input_event e = { .time = { 123, 456789 }, .type = type, .code = code, .value = value };
    return feed(o, &e);
}
static int self_test(void)
{
    struct observer o = { .fd = -1 };
    for (unsigned i = 0; i < sizeof(codes)/sizeof(codes[0]); i++) {
        o.supported[codes[i] / NBITS] |= 1UL << (codes[i] % NBITS);
        if (send_test(&o, EV_KEY, codes[i], 1) || send_test(&o, EV_KEY, codes[i], 0)) return 1;
    }
    if (send_test(&o, EV_KEY, KEY_A, 1) || send_test(&o, EV_SYN, SYN_DROPPED, 0) ||
        send_test(&o, EV_KEY, KEY_VOLUMEUP, 1) || send_test(&o, EV_SYN, SYN_REPORT, 0) ||
        send_test(&o, EV_KEY, KEY_VOLUMEUP, 1) || send_test(&o, EV_KEY, KEY_VOLUMEUP, 0)) return 1;
    if (o.keys != 10 || o.presses != 5 || o.releases != 5 || o.drops != 1 || o.resyncs != 1 || o.lost || sizeof(struct input_event) != 24) return 1;
    puts("KEY_OBSERVER_SELF_TEST=PASS keys=10 presses=5 releases=5 drops=1 resyncs=1 input_event_bytes=24");
    puts("BOUNDARY: synthetic decoder/state test; no evdev ioctl, GPIO, PMIC or physical key emulation");
    return 0;
}
int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc == 2 && !strcmp(argv[1], "--self-test")) return self_test();
    if (argc != 2 || strncmp(argv[1], "/dev/input/event", 16)) {
        fprintf(stderr, "Usage: %s /dev/input/eventN | --self-test\n", argv[0]); return 2;
    }
    const char *suffix = argv[1] + 16;
    if (!*suffix || strspn(suffix, "0123456789") != strlen(suffix)) return 2;
    struct observer o = { .fd = open(argv[1], O_RDONLY | O_CLOEXEC) };
    if (o.fd < 0) { perror("KEY_LOG open"); return 1; }
    char name[256] = {0};
    if (ioctl(o.fd, EVIOCGNAME(sizeof(name)), name) < 0 ||
        ioctl(o.fd, EVIOCGBIT(EV_KEY, sizeof(o.supported)), o.supported) < 0) {
        perror("KEY_LOG identity/capabilities"); close(o.fd); return 1;
    }
    if (!strstr(name, "gpio-keys") && !strstr(name, "gpio_keys") && !strstr(name, "s2mpu06-pwrkey")) {
        fprintf(stderr, "KEY_LOG unsupported input identity: %s\n", name); close(o.fd); return 1;
    }
    unsigned supported = 0;
    for (unsigned i = 0; i < sizeof(codes)/sizeof(codes[0]); i++) supported += bit(o.supported, codes[i]);
    if (!supported || snapshot(&o)) { close(o.fd); return 1; }
    struct sigaction action = { .sa_handler = stop };
    sigemptyset(&action.sa_mask); sigaction(SIGTERM, &action, NULL); sigaction(SIGINT, &action, NULL);
    printf("KEY_LOG_READY device=%s name=%s native_event_bytes=%zu no_actions=1 no_grab=1\n", argv[1], name, sizeof(struct input_event));
    int status = 0;
    while (!stopped) {
        struct input_event events[32];
        ssize_t n = read(o.fd, events, sizeof(events));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0 || (size_t)n % sizeof(events[0])) { perror("KEY_LOG read"); status = 1; break; }
        for (size_t i = 0; i < (size_t)n / sizeof(events[0]); i++)
            if (feed(&o, &events[i])) { status = 1; stopped = 1; break; }
    }
    printf("KEY_LOG_STOP keys=%u drops=%u resyncs=%u status=%d\n", o.keys, o.drops, o.resyncs, status);
    close(o.fd); return status;
}
