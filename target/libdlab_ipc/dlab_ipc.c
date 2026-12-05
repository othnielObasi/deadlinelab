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
#define REAL_MsgSend      dlab_real.send
#define REAL_MsgReceive   dlab_real.receive
#define REAL_MsgReply     dlab_real.reply
#define REAL_MsgSendPulse dlab_real.pulse
#else
#define REAL_MsgSend      MsgSend
#define REAL_MsgReceive   MsgReceive
#define REAL_MsgReply     MsgReply
#define REAL_MsgSendPulse MsgSendPulse
#endif

static dlab_ring_t *g_ring;
static int g_on;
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
    g_ring = dlab_ring_create_shm(g_name, slots, name, SYSPAGE_ENTRY(qtime)->cycles_per_sec);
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

static inline void rec(uint16_t kind, int64_t id, int64_t status, const void *data, size_t n)
{
    int saved_errno = errno;            /* recording must never change what the caller sees */
    dlab_event_t ev;
    ev.t = ClockCycles();
    ev.seq = 0;
    ev.pid = g_pid;
    ev.tid = (uint32_t)pthread_self();
    ev.kind = kind;
    ev.id = id;
    ev.status = status;
    ev.full_len = (uint32_t)n;
    ev.len = (uint16_t)(n > DLAB_PAYLOAD_MAX ? DLAB_PAYLOAD_MAX : n);
    if (data != NULL && ev.len > 0) {
        memcpy(ev.payload, data, ev.len);
    } else {
        ev.len = 0;
    }
    dlab_ring_push(g_ring, &ev);
    errno = saved_errno;
}

void dlab_rec_mark(int64_t code, int64_t value)
{
    if (g_on) {
        rec(DLAB_EV_MARK, code, value, NULL, 0);
    }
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
