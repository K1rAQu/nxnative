// Two questions .NET's garbage collector asks the Mac's kernel, and which Machlator refuses. Without the first .NET does not start ("Fatal error. .NET runtime failed to initialize."),
// without the second it ends the program at its first collection. Like aes.c, linked before the system's library, so .NET uses these.
// Each asks the system first and answers itself only when the system refuses and the kernel underneath is Linux: on a Mac nothing changes.
#include <dlfcn.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <unistd.h>

#define OWN __attribute__((visibility("hidden"), used))
enum { OWN_NAME = 0x4e58 };   // {CTL_KERN, OWN_NAME}: the number given out here for "kern.memorystatus_level"; the system has none that high

// Free memory in percent, from Linux's /proc/meminfo; -1 where there is no such file (a Mac).
static int free_percent(void) {
    char text[512];
    const int fd = open("/proc/meminfo", O_RDONLY);
    if (fd < 0) return -1;
    const ssize_t n = read(fd, text, sizeof text - 1);
    close(fd);
    text[n > 0 ? n : 0] = 0;
    const char *total = strstr(text, "MemTotal:"), *available = strstr(text, "MemAvailable:");
    const unsigned long long t = total ? strtoull(total + 9, NULL, 10) : 0, a = available ? strtoull(available + 13, NULL, 10) : 0;
    return t && a <= t ? (int)(a * 100 / t) : 50;
}

typedef int name_fn(const char *, int *, size_t *);
typedef int sysctl_fn(int *, u_int, void *, size_t *, void *, size_t);
typedef kern_return_t threads_fn(task_inspect_t, thread_act_array_t *, mach_msg_type_number_t *);

OWN int sysctlnametomib(const char *name, int *mib, size_t *count) {
    name_fn *system = (name_fn *)dlsym(RTLD_DEFAULT, "sysctlnametomib");
    const int r = system && system != sysctlnametomib ? system(name, mib, count) : -1;
    if (r == 0 || strcmp(name, "kern.memorystatus_level") != 0 || free_percent() < 0) return r;
    if (mib) {
        if (*count < 2) return -1;
        mib[0] = CTL_KERN;
        mib[1] = OWN_NAME;
    }
    *count = 2;
    return 0;
}

OWN int sysctl(int *mib, u_int count, void *old, size_t *size, void *new_value, size_t new_size) {
    if (count == 2 && mib[0] == CTL_KERN && mib[1] == OWN_NAME) {
        const int level = free_percent();
        if (!old || !size || *size < sizeof level || level < 0) return -1;
        memcpy(old, &level, sizeof level);
        *size = sizeof level;
        return 0;
    }
    static sysctl_fn *system;   // the same answer whichever thread finds it first
    if (!system) system = (sysctl_fn *)dlsym(RTLD_DEFAULT, "sysctl");
    return system && system != sysctl ? system(mib, count, old, size, new_value, new_size) : -1;
}

// Linux's membarrier(command, 0): every running thread of this process passes a memory barrier before it returns.
static long membarrier(long command) {
    register long x0 __asm("x0") = command, x1 __asm("x1") = 0, x2 __asm("x2") = 0, x8 __asm("x8") = 283;
    __asm volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory", "cc");
    return x0;
}

// .NET lists the threads for one purpose: reading each one's registers makes it pass a memory barrier. On Linux one call does that for all of them, so the list handed back is empty.
OWN kern_return_t task_threads(task_inspect_t task, thread_act_array_t *list, mach_msg_type_number_t *count) {
    enum { ASK = 0, REGISTER = 1 << 4, BARRIER = 1 << 3, GLOBAL = 1 };
    static atomic_int linux_kernel;   // 0 not known yet, 1 yes
    if (!atomic_load(&linux_kernel)) {
        threads_fn *system = (threads_fn *)dlsym(RTLD_DEFAULT, "task_threads");
        const kern_return_t r = system && system != task_threads ? system(task, list, count) : KERN_FAILURE;
        if (r == KERN_SUCCESS || free_percent() < 0) return r;
        membarrier(REGISTER);
        atomic_store(&linux_kernel, 1);
    }
    atomic_thread_fence(memory_order_seq_cst);
    if (membarrier(BARRIER) < 0 && membarrier(GLOBAL) < 0) return KERN_FAILURE;
    *list = NULL;
    *count = 0;
    return KERN_SUCCESS;
}
