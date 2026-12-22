// .NET's file and wait calls are built with Apple's "$NOCANCEL" names (the same calls, only no points where pthread_cancel can end the thread). Machlator knows the plain names alone and
// answers a name it does not know with 0, which .NET would take for an opened file or a finished read. So libnxunpack.dylib has these names itself, each one the plain call.
// Nothing here cancels threads, so on a Mac nothing changes either. Like aes.c, linked before the system's library.
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <sys/mman.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define NAMED(name) __asm("_" #name "$NOCANCEL") __attribute__((visibility("hidden"), used))
#define PLAIN(type, name, params, args) type nx_##name params NAMED(name); type nx_##name params { return name args; }

int nx_open(const char *path, int flags, ...) NAMED(open);
int nx_open(const char *path, int flags, ...) {
    int mode = 0;
    if (flags & O_CREAT) { va_list a; va_start(a, flags); mode = va_arg(a, int); va_end(a); }
    return open(path, flags, mode);
}
int nx_fcntl(int fd, int cmd, ...) NAMED(fcntl);
int nx_fcntl(int fd, int cmd, ...) {   // the argument is an int or a pointer: eight bytes on the stack either way, passed on as they are
    va_list a;
    va_start(a, cmd);
    void *arg = va_arg(a, void *);
    va_end(a);
    return fcntl(fd, cmd, arg);
}
PLAIN(ssize_t, read, (int fd, void *b, size_t n), (fd, b, n))
PLAIN(ssize_t, write, (int fd, const void *b, size_t n), (fd, b, n))
PLAIN(ssize_t, pread, (int fd, void *b, size_t n, off_t at), (fd, b, n, at))
PLAIN(ssize_t, pwrite, (int fd, const void *b, size_t n, off_t at), (fd, b, n, at))
PLAIN(ssize_t, preadv, (int fd, const struct iovec *v, int n, off_t at), (fd, v, n, at))
PLAIN(ssize_t, pwritev, (int fd, const struct iovec *v, int n, off_t at), (fd, v, n, at))
PLAIN(int, fsync, (int fd), (fd))
PLAIN(int, msync, (void *p, size_t n, int flags), (p, n, flags))
PLAIN(int, nanosleep, (const struct timespec *t, struct timespec *left), (t, left))
PLAIN(int, poll, (struct pollfd *f, nfds_t n, int ms), (f, n, ms))
PLAIN(int, pthread_cond_wait, (pthread_cond_t *c, pthread_mutex_t *m), (c, m))
PLAIN(int, waitid, (idtype_t t, id_t id, siginfo_t *info, int options), (t, id, info, options))
PLAIN(pid_t, waitpid, (pid_t pid, int *status, int options), (pid, status, options))
