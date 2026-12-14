/*
 * dlab_preload.c - record an existing QNX program without rebuilding it.
 *
 *   LD_PRELOAD=/path/to/libdlab_preload.so ./your-program
 *
 * The dynamic linker loads this library first, so its MsgSend (and the
 * multi-part MsgSendv, MsgSendvs, MsgSendsv), MsgReceive, MsgReceivev,
 * MsgReceivePulse, MsgReply, MsgReplyv, MsgError and MsgSendPulse are the
 * ones the program calls. Each records
 * the call into the program's ring (exactly as the linked-in wrappers do)
 * and forwards to the real function in libc, found with dlsym(RTLD_NEXT).
 *
 * POSIX I/O to resource managers is recorded as well: on QNX 8.0 the C
 * library sends read(), write(), devctl() and the rest as messages through
 * MsgSend and its forms, which resolve to the ones here. open() and openat()
 * are recorded with their path, so each of those messages can be named by its
 * device (/dev/can0, /dev/ser1).
 *
 * The ring is named after the program (or DLAB_COMPONENT, if set); a
 * second running copy of the same program records as <name>.<pid>.
 * Recording is on unless DLAB_RECORD=0. Run dlab-recorder first, with
 * --components naming the programs, or --all.
 *
 * Limits: programs linked statically cannot be preloaded.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#define DLAB_IPC_NO_REDIRECT
#include "dlab_ipc.h"
#include "dlab_preload.h"
#include "dlab_ring.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

dlab_real_t dlab_real;

static void die(const char *what)
{
    /* Without the real function every message call would fail: stop at once
       and say why, rather than let the program misbehave. */
    fprintf(stderr, "dlab-preload: cannot find %s in the C library (%s)\n", what, dlerror());
    _exit(127);
}

static void resolve(void)
{
    if (__atomic_load_n(&dlab_real.send, __ATOMIC_ACQUIRE) != NULL) {
        return;
    }
    void *p;
#define DLAB_RESOLVE(field, name) \
    do { if ((p = dlsym(RTLD_NEXT, name)) == NULL) die(name); memcpy(&dlab_real.field, &p, sizeof p); } while (0)
    DLAB_RESOLVE(name_open, "name_open");
    DLAB_RESOLVE(name_close, "name_close");
    DLAB_RESOLVE(attach, "ConnectAttach");
    DLAB_RESOLVE(detach, "ConnectDetach");
    DLAB_RESOLVE(sendv, "MsgSendv");
    DLAB_RESOLVE(sendvs, "MsgSendvs");
    DLAB_RESOLVE(sendsv, "MsgSendsv");
    DLAB_RESOLVE(receive, "MsgReceive");
    DLAB_RESOLVE(receivev, "MsgReceivev");
    DLAB_RESOLVE(receive_pulse, "MsgReceivePulse");
    DLAB_RESOLVE(reply, "MsgReply");
    DLAB_RESOLVE(replyv, "MsgReplyv");
    DLAB_RESOLVE(error, "MsgError");
    DLAB_RESOLVE(pulse, "MsgSendPulse");
    DLAB_RESOLVE(open, "open");
    DLAB_RESOLVE(openat, "openat");
#undef DLAB_RESOLVE
    if ((p = dlsym(RTLD_NEXT, "MsgSend")) == NULL) die("MsgSend");
    long (*send)(int, const void *, size_t, void *, size_t);
    memcpy(&send, &p, sizeof p);
    /* Last, with release order: another thread that sees send set also sees the rest. */
    __atomic_store_n(&dlab_real.send, send, __ATOMIC_RELEASE);
}

/* The program's name, from the OS: /proc/self/exefile on QNX, /proc/self/comm on Linux. */
static void program_name(char *out, size_t len)
{
    char buf[256] = "";
    const char *sources[] = { "/proc/self/exefile", "/proc/self/comm" };
    for (size_t i = 0; i < sizeof sources / sizeof sources[0] && buf[0] == '\0'; i++) {
        FILE *f = fopen(sources[i], "r");
        if (f != NULL) {
            if (fgets(buf, sizeof buf, f) == NULL) buf[0] = '\0';
            fclose(f);
        }
    }
    buf[strcspn(buf, "\r\n")] = '\0';
    const char *base = strrchr(buf, '/') ? strrchr(buf, '/') + 1 : buf;
    if (*base == '\0') {
        snprintf(out, len, "pid-%d", (int)getpid());
        return;
    }
    snprintf(out, len, "%s", base);
}

/* Ring names allow letters, digits, '.', '_' and '-'; anything else becomes '_'. */
static void sanitise(char *s)
{
    for (; *s; s++) {
        if (!((*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z') || (*s >= '0' && *s <= '9')
              || *s == '.' || *s == '_' || *s == '-')) {
            *s = '_';
        }
    }
}

__attribute__((constructor))
static void dlab_preload_start(void)
{
    resolve();
    const char *flag = getenv("DLAB_RECORD");
    if (flag != NULL && strcmp(flag, "0") == 0) {
        return;                                  /* explicitly off */
    }
    char name[DLAB_COMPONENT_MAX];
    const char *given = getenv("DLAB_COMPONENT");
    if (given != NULL && given[0] != '\0') {
        snprintf(name, sizeof name, "%s", given);
    } else {
        program_name(name, sizeof name);
    }
    sanitise(name);
    /* dlab_rec_init() records only when DLAB_RECORD=1. Set it for that call
       alone, then give the program its environment back unchanged: a program
       with DeadlineLab's wrappers built in (dlab_rec_init in its main) must not
       switch its own recording on too, or every message is recorded twice. */
    char saved[32];
    int was_set = flag != NULL;
    if (was_set) snprintf(saved, sizeof saved, "%s", flag);   /* setenv may invalidate flag */
    setenv("DLAB_RECORD", "1", 1);
    int rc = dlab_rec_init(name);
    if (was_set) setenv("DLAB_RECORD", saved, 1); else unsetenv("DLAB_RECORD");
    if (rc == 1 && getenv("DLAB_QUIET") == NULL) {
        fprintf(stderr, "dlab-preload: recording %s (pid %d)\n", name, (int)getpid());
    }
}

long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes)
{
    resolve();
    return dlab_MsgSend(coid, smsg, sbytes, rmsg, rbytes);
}

rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info)
{
    resolve();
    return dlab_MsgReceive(chid, msg, bytes, info);
}

int MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes)
{
    resolve();
    return dlab_MsgReply(rcvid, status, msg, bytes);
}

int MsgSendPulse(int coid, int priority, int code, long value)
{
    resolve();
    return dlab_MsgSendPulse(coid, priority, code, value);
}

long MsgSendv(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts)
{
    resolve();
    return dlab_MsgSendv(coid, siov, sparts, riov, rparts);
}

long MsgSendvs(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes)
{
    resolve();
    return dlab_MsgSendvs(coid, siov, sparts, rmsg, rbytes);
}

long MsgSendsv(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts)
{
    resolve();
    return dlab_MsgSendsv(coid, smsg, sbytes, riov, rparts);
}

rcvid_t MsgReceivev(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info)
{
    resolve();
    return dlab_MsgReceivev(chid, iov, parts, info);
}

int MsgReceivePulse(int chid, void *pulse, size_t bytes, struct _msg_info *info)
{
    resolve();
    return dlab_MsgReceivePulse(chid, pulse, bytes, info);
}

int MsgReplyv(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts)
{
    resolve();
    return dlab_MsgReplyv(rcvid, status, iov, parts);
}

int MsgError(rcvid_t rcvid, int err)
{
    resolve();
    return dlab_MsgError(rcvid, err);
}

/* open() passes a mode only when it may create the file. */
static int needs_mode(int oflag)
{
#ifdef O_TMPFILE
    if ((oflag & O_TMPFILE) == O_TMPFILE) return 1;
#endif
    return (oflag & O_CREAT) != 0;
}

int open(const char *path, int oflag, ...)
{
    resolve();
    int mode = 0;
    if (needs_mode(oflag)) {
        va_list ap;
        va_start(ap, oflag);
        mode = va_arg(ap, int);
        va_end(ap);
    }
    int fd = dlab_real.open(path, oflag, mode);
    dlab_rec_open(fd, path);                    /* keeps errno, and skips a failed open */
    return fd;
}

int openat(int dirfd, const char *path, int oflag, ...)
{
    resolve();
    int mode = 0;
    if (needs_mode(oflag)) {
        va_list ap;
        va_start(ap, oflag);
        mode = va_arg(ap, int);
        va_end(ap);
    }
    int fd = dlab_real.openat(dirfd, path, oflag, mode);
    dlab_rec_open(fd, path);
    return fd;
}

int name_open(const char *name, int flags) { resolve(); return dlab_name_open(name, flags); }
int name_close(int coid) { resolve(); return dlab_name_close(coid); }
int ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags) { resolve(); return dlab_ConnectAttach(nd,pid,chid,index,flags); }
int ConnectDetach(int coid) { resolve(); return dlab_ConnectDetach(coid); }
