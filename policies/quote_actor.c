/* Linux x86-64. One immutable, statically linked policy per observation.
 * Only the supervisor owns the task, event log, browser and input devices.
 * No worker-selected paths, adapters, tools, scripts or subprocesses.
 */
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <unistd.h>

#define ALLOW BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW)
#define STOP BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS)
#define LOAD(field) BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, field))
#define IS(value, yes, no) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, value, yes, no)
#define SEND(line) do { \
    ssize_t n = write(STDOUT_FILENO, line "\n", sizeof(line)); \
    _exit(n == (ssize_t)sizeof(line) ? 0 : 5); \
} while (0)

static void restrict_worker(void) {
    struct sock_filter filter[] = {
        LOAD(arch), IS(AUDIT_ARCH_X86_64, 1, 0), STOP,
        LOAD(nr),
        IS(SYS_exit, 0, 1), ALLOW,
        IS(SYS_exit_group, 0, 1), ALLOW,
        IS(SYS_read, 0, 3), LOAD(args[0]), IS(STDIN_FILENO, 0, 1), ALLOW,
        /* Load nr again so that a wrong read fd cannot be taken for write. */
        LOAD(nr),
        IS(SYS_write, 0, 3), LOAD(args[0]), IS(STDOUT_FILENO, 0, 1), ALLOW,
        STOP
    };
    struct sock_fprog program = {sizeof(filter) / sizeof(filter[0]), filter};
    struct rlimit zero = {0, 0};
    if (setrlimit(RLIMIT_CORE, &zero) != 0 ||
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 ||
        prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &program) != 0) {
        _exit(2);
    }
}

static struct {
    uint8_t accepted, changed;
    uint8_t rgb[160][240][3];
} input;

static int button_visible(void) {
    /* Two solid regions in the fixed-layout submit button, away from its text. */
    for (int y = 102; y <= 106; y += 2) {
        for (int x = 85; x <= 155; x += 70) {
            const uint8_t *p = input.rgb[y][x];
            if (p[0] > 20 || p[1] < 110 || p[1] > 135 || p[2] < 90 || p[2] > 112)
                return 0;
        }
    }
    return 1;
}

int main(void) {
    restrict_worker();
    size_t count = 0;
    while (count < sizeof(input)) {
        ssize_t n = read(STDIN_FILENO, (uint8_t *)&input + count, sizeof(input) - count);
        if (n <= 0) _exit(3);
        count += (size_t)n;
    }
    /* Fixed negative controls, only available to the trusted test harness. */
    if (input.changed == 250) syscall(SYS_execve, "/denied", NULL, NULL);
    if (input.changed == 251) syscall(SYS_access, "/denied", F_OK);
    if (input.changed == 252) syscall(SYS_socket, 1, 1, 0);
    if (input.changed > 1 || !button_visible()) _exit(4);
    switch (input.accepted) {
        case 0: SEND("C 625 357");
        case 1: SEND("T \"90\"");
        case 2: SEND("C 625 482");
        case 3: SEND("T \"180\"");
        case 4:
            if (!input.changed) SEND("C 500 655");
            SEND("C 625 357");
        case 5: if (input.changed) SEND("K select_all"); break;
        case 6: if (input.changed) SEND("T \"85\""); break;
        case 7: if (input.changed) SEND("C 500 655"); break;
    }
    _exit(4);
}
