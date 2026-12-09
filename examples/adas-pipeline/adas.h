/*
 * adas.h - a small driver-assistance pipeline for QNX 8.0, written without any
 * DeadlineLab code, to show DeadlineLab measuring a system it was not built into.
 *
 *   cpu 0:  camera -> perception -> planner -> brake-ecu
 *                                       |
 *   cpu 1:                          map-server <- hmi
 *
 * Plain QNX: name_attach/name_open, MsgSendv/MsgReceivev/MsgReplyv/MsgSendsv,
 * MsgError, SCHED_FIFO priorities and a CPU runmask (two CPUs needed).
 *
 * The timing problem it contains is head-of-line blocking: map-server is single
 * threaded and serves both the planner (a 200 us map query on the braking path)
 * and the hmi (a 15 ms tile update, then 200 ms asleep). A query that arrives
 * during an update waits for it to finish, whatever its priority, because the one
 * thread that could take it is busy, so the brake command can miss its budget.
 * `map-server 2` (a second receive thread) is the fix.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef ADAS_H
#define ADAS_H

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/dispatch.h>
#include <sys/iomsg.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>

/* Application message types, above the QNX I/O range (_IO_MAX). */
enum {
    ADAS_FRAME     = 0x0201,   /* camera     -> perception */
    ADAS_OBJECTS   = 0x0202,   /* perception -> planner */
    ADAS_BRAKE     = 0x0203,   /* planner    -> brake-ecu */
    ADAS_MAP_QUERY = 0x0301,   /* planner    -> map-server */
    ADAS_TILE      = 0x0302,   /* hmi        -> map-server */
    ADAS_STOP      = 0x02FF,   /* end of run, passed down the pipeline */
};

typedef struct {
    uint16_t type;
    uint16_t subtype;
    uint32_t frame;            /* the frame number, the same from camera to brake */
    uint64_t t_capture;        /* ClockCycles() when the camera captured the frame */
} adas_hdr_t;

typedef union {
    uint16_t       type;
    struct _pulse  pulse;
    adas_hdr_t     hdr;
    unsigned char  raw[64];
} adas_msg_t;

static inline uint64_t adas_cps(void) { return SYSPAGE_ENTRY(qtime)->cycles_per_sec; }

static inline void adas_spin_us(uint32_t us)
{
    uint64_t end = ClockCycles() + (uint64_t)us * adas_cps() / 1000000u;
    while (ClockCycles() < end) { }
}

/* SCHED_FIFO at `priority`, pinned to `cpu`; exits if either is refused. */
static inline void adas_realtime(const char *who, int priority, int cpu)
{
    struct sched_param sp = { .sched_priority = priority };
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    unsigned mask = 1u << cpu;
    if (rc != 0 || ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)mask) == -1) {
        fprintf(stderr, "%s: cannot run at priority %d on cpu %d (run as root)\n", who, priority, cpu);
        exit(EXIT_FAILURE);
    }
}

static inline name_attach_t *adas_attach(const char *who, const char *name)
{
    name_attach_t *att = name_attach(NULL, name, 0);
    if (att == NULL) {
        fprintf(stderr, "%s: name_attach %s: %s\n", who, name, strerror(errno));
        exit(EXIT_FAILURE);
    }
    return att;
}

static inline int adas_open(const char *who, const char *name)
{
    for (int waited = 0; waited < 5000; waited += 50) {
        int coid = name_open(name, 0);
        if (coid != -1) return coid;
        usleep(50 * 1000);
    }
    fprintf(stderr, "%s: cannot open %s\n", who, name);
    exit(EXIT_FAILURE);
}

/* The usual name_attach server housekeeping. Returns the rcvid of an application
   message, or 0 when the message was handled here and the caller should receive again. */
static inline rcvid_t adas_housekeeping(rcvid_t rcvid, const adas_msg_t *msg)
{
    if (rcvid == 0) {                                   /* a pulse */
        if (msg->pulse.code == _PULSE_CODE_DISCONNECT) ConnectDetach(msg->pulse.scoid);
        return 0;
    }
    if (msg->type == _IO_CONNECT) {                     /* a client's name_open */
        MsgReply(rcvid, EOK, NULL, 0);
        return 0;
    }
    if (msg->type > _IO_BASE && msg->type <= _IO_MAX) { /* other I/O: not ours */
        MsgError(rcvid, ENOSYS);
        return 0;
    }
    return rcvid;
}

static inline void adas_send_or_die(const char *who, int coid, const adas_hdr_t *h)
{
    if (MsgSend(coid, h, sizeof *h, NULL, 0) == -1) {
        fprintf(stderr, "%s: send of frame %u failed: %s\n", who, h->frame, strerror(errno));
        exit(EXIT_FAILURE);
    }
}

#endif /* ADAS_H */
