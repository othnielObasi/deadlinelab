/*
 * dlab_ipc.c - recording wrappers for QNX message passing. See dlab_ipc.h.
 *
 * Hot path: one branch when recording is off; when on, a ClockCycles()
 * read, a copy of at most DLAB_PAYLOAD_MAX bytes and a lock-free ring
 * push. No system calls, no locks, no allocation.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#define DLAB_IPC_NO_REDIRECT
#include "dlab_ipc.h"
#include "dlab_ring.h"

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/mman.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/syspage.h>

#define DLAB_DEFAULT_SLOTS 16384u

/* The kernel calls these wrappers forward to. Linked into a program, they
   are libc's own. In the preload library (dlab_preload.c), which defines
   MsgSend and friends itself, they are found with dlsym(RTLD_NEXT): calling
   MsgSend directly there would call the wrapper again, forever. */
#ifdef DLAB_PRELOAD
#include "dlab_preload.h"
#define REAL_MsgSend         dlab_real.send
#define REAL_MsgSendv        dlab_real.sendv
#define REAL_MsgSendvs       dlab_real.sendvs
#define REAL_MsgSendsv       dlab_real.sendsv
#define REAL_MsgReceive      dlab_real.receive
#define REAL_MsgReceivev     dlab_real.receivev
#define REAL_MsgReceivePulse dlab_real.receive_pulse
#define REAL_MsgReply        dlab_real.reply
#define REAL_MsgReplyv       dlab_real.replyv
#define REAL_MsgError        dlab_real.error
#define REAL_MsgSendPulse    dlab_real.pulse
#else
#define REAL_MsgSend         MsgSend
#define REAL_MsgSendv        MsgSendv
#define REAL_MsgSendvs       MsgSendvs
#define REAL_MsgSendsv       MsgSendsv
#define REAL_MsgReceive      MsgReceive
#define REAL_MsgReceivev     MsgReceivev
#define REAL_MsgReceivePulse MsgReceivePulse
#define REAL_MsgReply        MsgReply
#define REAL_MsgReplyv       MsgReplyv
#define REAL_MsgError        MsgError
#define REAL_MsgSendPulse    MsgSendPulse
#endif

static dlab_ring_t *g_ring;
static int g_on;
static size_t g_capture = DLAB_PAYLOAD_MAX;
static int g_extended;
static uint32_t g_pid;
static char g_name[64];

int dlab_rec_enabled(void)
{
    return g_on;
}

static void after_fork_in_child(void)
{
    g_pid = (uint32_t)getpid();
}

int dlab_rec_init(const char *component)
{
    const char *flag = getenv("DLAB_RECORD");
    if (flag == NULL || strcmp(flag, "1") != 0 || component == NULL) {
        return 0;
    }
    g_capture = DLAB_PAYLOAD_MAX;
    g_extended = 0;
    const char *capture = getenv("DLAB_CAPTURE");
    if (capture != NULL) {
        char *end;
        errno = 0;
        unsigned long value = strtoul(capture, &end, 10);
        if (errno || end == capture || *end || value < DLAB_PAYLOAD_MAX || value > DLAB_CAPTURE_MAX) {
            fprintf(stderr, "dlab: DLAB_CAPTURE must be 48..1024 bytes\n");
            return -1;
        }
        g_capture = (size_t)value;
        g_extended = 1;
    }
    uint32_t slots = DLAB_DEFAULT_SLOTS;
    const char *env_slots = getenv("DLAB_RING_SLOTS");
    if (env_slots != NULL && atoi(env_slots) > 0) {
        slots = (uint32_t)atoi(env_slots);
    }
    slots = dlab_ring_capacity(slots);
    /* A second running copy of the same program must not take over the first
       one's ring: its events would be lost while the recording still looked
       complete. The recorder clears rings left by earlier runs before anything
       starts, so a ring already there belongs to a running copy, and this one
       records as <component>.<pid> instead (dlab-recorder --all finds it). */
    char name[DLAB_COMPONENT_MAX];
    snprintf(name, sizeof name, "%s", component);
    dlab_ring_name(g_name, sizeof g_name, name);
    int fd = shm_open(g_name, O_RDONLY, 0);
    if (fd != -1) {
        close(fd);
        char pid[16];
        size_t n = (size_t)snprintf(pid, sizeof pid, ".%d", (int)getpid());
        size_t keep = strlen(name);
        if (keep > sizeof name - 1 - n) keep = sizeof name - 1 - n;
        memcpy(name + keep, pid, n + 1);
        dlab_ring_name(g_name, sizeof g_name, name);
        fprintf(stderr, "dlab: another %s is already recording; this copy records as %s\n", component, name);
    }
    g_ring = dlab_ring_create_shm_capture(g_name, slots, name, SYSPAGE_ENTRY(qtime)->cycles_per_sec, (uint32_t)g_capture);
    if (g_ring == NULL) {
        fprintf(stderr, "dlab: cannot create recording ring %s: %s\n", g_name, strerror(errno));
        return -1;
    }
    g_pid = (uint32_t)getpid();
    g_on = 1;
    /* A forked child keeps writing to the same ring (it is shared memory and
       safe for many writers), but must tag its events with its own pid. */
    static int atfork_done;
    if (!atfork_done) {
        pthread_atfork(NULL, NULL, after_fork_in_child);
        atfork_done = 1;
    }
    return 1;
}

void dlab_rec_close(void)
{
    g_on = 0;
    dlab_ring_close(g_ring);
    g_ring = NULL;
}

/* Record one event: `n` bytes at `data` (at most DLAB_PAYLOAD_MAX are kept) of a
   message whose full length is `full`. */
static inline void rec_parts(uint16_t kind, int64_t id, int64_t status, const void *data, size_t n, size_t full)
{
    int saved_errno = errno;            /* recording must never change what the caller sees */
    dlab_event_t ev = {0};
    ev.sender_priority = -1;
    ev.sender_policy = -1;
    size_t limit = kind == DLAB_EV_SEND ? g_capture : DLAB_PAYLOAD_MAX;
    if (kind == DLAB_EV_SEND && g_extended) {
        int policy;
        struct sched_param param;
        if (pthread_getschedparam(pthread_self(), &policy, &param) == 0) {
            ev.sender_priority = param.sched_priority;
            ev.sender_policy = policy;
        }
    }
    ev.t = ClockCycles();
    ev.seq = 0;
    ev.pid = g_pid;
    ev.tid = (uint32_t)pthread_self();
    ev.kind = kind;
    ev.id = id;
    ev.status = status;
    ev.full_len = full > UINT32_MAX ? UINT32_MAX : (uint32_t)full;
    ev.len = (uint16_t)(n > limit ? limit : n);
    if (data != NULL && ev.len > 0) {
        memcpy(ev.payload, data, ev.len);
    } else {
        ev.len = 0;
    }
    dlab_ring_push(g_ring, &ev);
    errno = saved_errno;
}

static inline void rec(uint16_t kind, int64_t id, int64_t status, const void *data, size_t n)
{
    rec_parts(kind, id, status, data, n, n);
}

/* A multi-part (iov) message as the one message it forms: copies its first `max`
   bytes, in order, into buf (*copied says how many) and returns its total length. */
static size_t gather(const struct iovec *iov, size_t parts, void *buf, size_t max, size_t *copied)
{
    size_t total = 0, n = 0;
    for (size_t i = 0; iov != NULL && i < parts; i++) {
        size_t len = iov[i].iov_len;
        if (n < max && iov[i].iov_base != NULL) {
            size_t take = len < max - n ? len : max - n;
            memcpy((unsigned char *)buf + n, iov[i].iov_base, take);
            n += take;
        }
        total = len > SIZE_MAX - total ? SIZE_MAX : total + len;
    }
    *copied = n;
    return total;
}

void dlab_rec_mark(int64_t code, int64_t value)
{
    if (g_on) {
        rec(DLAB_EV_MARK, code, value, NULL, 0);
    }
}

void dlab_rec_open(int fd, const char *path)
{
    if (!g_on || fd < 0 || path == NULL) {
        return;
    }
    /* The end of a path tells devices apart (/dev/can0, /dev/can1), so a long one keeps its end. */
    size_t n = strlen(path);
    const char *kept = n > DLAB_PAYLOAD_MAX ? path + (n - DLAB_PAYLOAD_MAX) : path;
    rec_parts(DLAB_EV_OPEN, fd, 0, kept, n > DLAB_PAYLOAD_MAX ? DLAB_PAYLOAD_MAX : n, n);
}

long dlab_MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes)
{
    if (!g_on) {
        return REAL_MsgSend(coid, smsg, sbytes, rmsg, rbytes);
    }
    rec(DLAB_EV_SEND, coid, 0, smsg, sbytes);
    long status = REAL_MsgSend(coid, smsg, sbytes, rmsg, rbytes);
    int saved_errno = errno;
    rec(DLAB_EV_SEND_DONE, coid, status == -1 ? -(long)saved_errno : status,
        status == -1 ? NULL : rmsg, status == -1 ? 0 : rbytes);
    errno = saved_errno;
    return status;
}

rcvid_t dlab_MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info)
{
    if (!g_on) {
        return REAL_MsgReceive(chid, msg, bytes, info);
    }
    /* The message length comes from _msg_info, so ask for it even when the
       caller did not. Recording `bytes` (the buffer size) would copy stale
       buffer contents and report the wrong length. */
    struct _msg_info local;
    struct _msg_info *mi = info != NULL ? info : &local;
    memset(&local, 0, sizeof local);
    rcvid_t rcvid = REAL_MsgReceive(chid, msg, bytes, mi);
    int saved_errno = errno;
    size_t n = 0;                                   /* -1: an error, recorded as -errno with no payload */
    if (rcvid == 0) {
        /* A pulse is written into the caller's buffer, which may be smaller than one. */
        n = bytes < sizeof(struct _pulse) ? bytes : sizeof(struct _pulse);
    } else if (rcvid > 0) {
        size_t got = (size_t)mi->msglen;            /* bytes actually copied into msg */
        n = got < bytes ? got : bytes;
    }
    rec(DLAB_EV_RECEIVE, chid, rcvid == -1 ? -(int64_t)saved_errno : (int64_t)rcvid, msg, n);
    errno = saved_errno;
    return rcvid;
}

int dlab_MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes)
{
    if (g_on) {
        rec(DLAB_EV_REPLY, (int64_t)rcvid, status, msg, bytes);
    }
    return REAL_MsgReply(rcvid, status, msg, bytes);
}

/* After a send returns: its status (or -errno), and the reply buffer as given. */
static void rec_send_done(int coid, long status, int saved_errno, const struct iovec *riov, size_t rparts,
                          const void *rmsg, size_t rbytes)
{
    if (status == -1) {
        rec(DLAB_EV_SEND_DONE, coid, -(long)saved_errno, NULL, 0);
    } else if (riov != NULL) {
        unsigned char buf[DLAB_PAYLOAD_MAX];
        size_t n, total = gather(riov, rparts, buf, sizeof buf, &n);
        rec_parts(DLAB_EV_SEND_DONE, coid, status, buf, n, total);
    } else {
        rec(DLAB_EV_SEND_DONE, coid, status, rmsg, rbytes);
    }
}

long dlab_MsgSendv(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts)
{
    if (!g_on) {
        return REAL_MsgSendv(coid, siov, sparts, riov, rparts);
    }
    unsigned char buf[DLAB_CAPTURE_MAX];
    size_t n, total = gather(siov, sparts, buf, g_capture, &n);
    rec_parts(DLAB_EV_SEND, coid, 0, buf, n, total);
    long status = REAL_MsgSendv(coid, siov, sparts, riov, rparts);
    int saved_errno = errno;
    rec_send_done(coid, status, saved_errno, riov, rparts, NULL, 0);
    errno = saved_errno;
    return status;
}

long dlab_MsgSendvs(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes)
{
    if (!g_on) {
        return REAL_MsgSendvs(coid, siov, sparts, rmsg, rbytes);
    }
    unsigned char buf[DLAB_CAPTURE_MAX];
    size_t n, total = gather(siov, sparts, buf, g_capture, &n);
    rec_parts(DLAB_EV_SEND, coid, 0, buf, n, total);
    long status = REAL_MsgSendvs(coid, siov, sparts, rmsg, rbytes);
    int saved_errno = errno;
    rec_send_done(coid, status, saved_errno, NULL, 0, rmsg, rbytes);
    errno = saved_errno;
    return status;
}

long dlab_MsgSendsv(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts)
{
    if (!g_on) {
        return REAL_MsgSendsv(coid, smsg, sbytes, riov, rparts);
    }
    rec(DLAB_EV_SEND, coid, 0, smsg, sbytes);
    long status = REAL_MsgSendsv(coid, smsg, sbytes, riov, rparts);
    int saved_errno = errno;
    rec_send_done(coid, status, saved_errno, riov, rparts, NULL, 0);
    errno = saved_errno;
    return status;
}

rcvid_t dlab_MsgReceivev(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info)
{
    if (!g_on) {
        return REAL_MsgReceivev(chid, iov, parts, info);
    }
    struct _msg_info local;
    struct _msg_info *mi = info != NULL ? info : &local;
    memset(&local, 0, sizeof local);
    rcvid_t rcvid = REAL_MsgReceivev(chid, iov, parts, mi);
    int saved_errno = errno;
    size_t capacity = 0;
    for (size_t i = 0; iov != NULL && i < parts; i++) {
        capacity = iov[i].iov_len > SIZE_MAX - capacity ? SIZE_MAX : capacity + iov[i].iov_len;
    }
    size_t got = 0;                                 /* bytes actually written into the parts */
    if (rcvid == 0) {
        got = capacity < sizeof(struct _pulse) ? capacity : sizeof(struct _pulse);
    } else if (rcvid > 0) {
        size_t msglen = mi->msglen < 0 ? 0 : (size_t)mi->msglen;
        got = msglen < capacity ? msglen : capacity;
    }
    unsigned char buf[DLAB_PAYLOAD_MAX];
    size_t n = 0;
    if (got > 0) {
        gather(iov, parts, buf, got < sizeof buf ? got : sizeof buf, &n);
    }
    rec_parts(DLAB_EV_RECEIVE, chid, rcvid == -1 ? -(int64_t)saved_errno : (int64_t)rcvid, buf, n, got);
    errno = saved_errno;
    return rcvid;
}

int dlab_MsgReceivePulse(int chid, void *pulse, size_t bytes, struct _msg_info *info)
{
    if (!g_on) {
        return REAL_MsgReceivePulse(chid, pulse, bytes, info);
    }
    int rc = REAL_MsgReceivePulse(chid, pulse, bytes, info);
    int saved_errno = errno;
    /* A pulse is written into the caller's buffer, which may be smaller than one. */
    size_t n = rc == -1 ? 0 : (bytes < sizeof(struct _pulse) ? bytes : sizeof(struct _pulse));
    rec(DLAB_EV_RECEIVE, chid, rc == -1 ? -(int64_t)saved_errno : 0, pulse, n);
    errno = saved_errno;
    return rc;
}

int dlab_MsgReplyv(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts)
{
    if (g_on) {
        unsigned char buf[DLAB_PAYLOAD_MAX];
        size_t n, total = gather(iov, parts, buf, sizeof buf, &n);
        rec_parts(DLAB_EV_REPLY, (int64_t)rcvid, status, buf, n, total);
    }
    return REAL_MsgReplyv(rcvid, status, iov, parts);
}

int dlab_MsgError(rcvid_t rcvid, int err)
{
    if (g_on) {
        rec(DLAB_EV_REPLY, (int64_t)rcvid, -(int64_t)err, NULL, 0);   /* a reply that is an error */
    }
    return REAL_MsgError(rcvid, err);
}

int dlab_MsgSendPulse(int coid, int priority, int code, long value)
{
    if (g_on) {
        /* Payload: int32 code, int32 0, int64 value. The value is a long on
           QNX 8.0, so all 64 bits are kept. */
        struct { int32_t code; int32_t zero; int64_t value; } pulse = { code, 0, value };
        rec(DLAB_EV_PULSE, coid, priority, &pulse, sizeof pulse);
    }
    return REAL_MsgSendPulse(coid, priority, code, value);
}

/* Lifecycle events record successful operations only; raw target IDs are diagnostic,
 * not portable replay addresses. Preserve the application's errno. */
#ifdef DLAB_PRELOAD
#define REAL_NAME_OPEN dlab_real.name_open
#define REAL_NAME_CLOSE dlab_real.name_close
#define REAL_ATTACH dlab_real.attach
#define REAL_DETACH dlab_real.detach
#else
#define REAL_NAME_OPEN name_open
#define REAL_NAME_CLOSE name_close
#define REAL_ATTACH ConnectAttach
#define REAL_DETACH ConnectDetach
#endif
int dlab_name_open(const char *name, int flags)
{
    int coid = REAL_NAME_OPEN(name, flags), saved = errno;
    if (g_on && coid >= 0 && name) rec(DLAB_EV_NAME_OPEN, coid, flags, name, strlen(name));
    errno = saved;
    return coid;
}
int dlab_name_close(int coid)
{
    int rc = REAL_NAME_CLOSE(coid), saved = errno;
    if (g_on && rc == 0) rec(DLAB_EV_DETACH, coid, 0, NULL, 0);
    errno = saved;
    return rc;
}
int dlab_ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags)
{
    int coid = REAL_ATTACH(nd,pid,chid,index,flags), saved = errno;
    if (g_on && coid >= 0) {
        /* Explicit little-endian encoding, independent of struct padding. */
        uint32_t fields[] = {nd, (uint32_t)pid, (uint32_t)chid, index, (uint32_t)flags};
        unsigned char data[20];
        for (size_t i=0;i<5;i++) for (size_t j=0;j<4;j++) data[4*i+j]=(unsigned char)(fields[i]>>(8*j));
        rec(DLAB_EV_ATTACH, coid, 0, data, sizeof data);
    }
    errno = saved;
    return coid;
}
int dlab_ConnectDetach(int coid)
{
    int rc = REAL_DETACH(coid), saved = errno;
    if (g_on && rc == 0) rec(DLAB_EV_DETACH, coid, 0, NULL, 0);
    errno = saved;
    return rc;
}
