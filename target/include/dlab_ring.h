/*
 * dlab_ring.h - lock-free event ring in shared memory.
 *
 * Producers are the instrumented components (one ring per process, any
 * number of threads). The single consumer is dlab-recorder, in another
 * process. Rules that keep the real-time path safe:
 *
 *   - Writing never blocks and never makes a system call.
 *   - When the ring is full the event is dropped and counted, never waited for.
 *   - A slot is published only after it is fully written (release store),
 *     so the consumer never reads a half-written event.
 *
 * Portable C11 + POSIX shared memory: builds on QNX 8.0 and on Linux,
 * where the unit tests run.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_RING_H
#define DLAB_RING_H

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

#define DLAB_RING_MAGIC    0x444c4142u   /* "DLAB" */
#define DLAB_RING_VERSION  4u
#define DLAB_PAYLOAD_MAX   48            /* bytes of each message kept; full length is recorded too */
#define DLAB_CAPTURE_MAX 1024
#define DLAB_COMPONENT_MAX 32

enum dlab_ev_kind {
    DLAB_EV_SEND      = 1,   /* MsgSend called: outgoing message */
    DLAB_EV_SEND_DONE = 2,   /* MsgSend returned: status, reply bytes */
    DLAB_EV_RECEIVE   = 3,   /* MsgReceive returned: message or pulse */
    DLAB_EV_REPLY     = 4,   /* MsgReply called */
    DLAB_EV_PULSE     = 5,   /* MsgSendPulse called */
    DLAB_EV_MARK      = 6,   /* application marker */
    DLAB_EV_NAME_OPEN = 8,
    DLAB_EV_ATTACH = 9,
    DLAB_EV_DETACH = 10,
    DLAB_EV_OPEN      = 7    /* open() returned a descriptor: its path (preload library) */
};

typedef struct {
    uint64_t seq;        /* position in this ring, from 0; gaps mean drops */
    uint64_t t;          /* ClockCycles() when the event happened */
    uint32_t pid;
    uint32_t tid;
    uint16_t kind;       /* enum dlab_ev_kind */
    uint16_t len;        /* payload bytes kept, up to the configured capture capacity */
    uint32_t full_len;   /* message length before truncation */
    int64_t  id;         /* coid (send, pulse), chid (receive), rcvid (reply), code (mark) */
    int64_t  status;     /* return value, reply status, pulse priority or mark value */
    int32_t sender_priority; /* -1 unavailable; only captured on opted-in sends */
    int32_t sender_policy; /* -1 unavailable; native scheduling policy */
    uint8_t  payload[DLAB_CAPTURE_MAX];
} dlab_event_t;

typedef struct {
    _Atomic uint64_t ready;  /* seq + 1 once ev is fully written */
    dlab_event_t ev;
} dlab_slot_t;

typedef struct {
    _Atomic uint32_t magic;      /* set last, so a half-initialised ring is never used */
    uint32_t version;
    uint32_t capacity;           /* number of slots, a power of two */
    uint32_t payload_capacity;
    uint32_t slot_size;
    uint64_t cycles_per_sec;
    char     component[DLAB_COMPONENT_MAX];
    _Atomic uint64_t head;       /* next sequence number to claim */
    _Atomic uint64_t tail;       /* next sequence number to read */
    _Atomic uint64_t dropped;    /* events lost because the ring was full */
    _Alignas(dlab_slot_t) unsigned char slots[];
} dlab_ring_t;

/* Bytes needed for a ring of `capacity` slots. */
size_t dlab_ring_bytes(uint32_t capacity);
size_t dlab_ring_bytes_capture(uint32_t capacity, uint32_t capture);
int dlab_ring_init_capture(dlab_ring_t *r, uint32_t capacity, const char *component, uint64_t cycles_per_sec, uint32_t capture);
dlab_ring_t *dlab_ring_create_shm_capture(const char *name, uint32_t capacity, const char *component, uint64_t cycles_per_sec, uint32_t capture);

/* Round up to a power of two between 16 and 2^20. */
uint32_t dlab_ring_capacity(uint32_t requested);

/* Initialise ring memory (already allocated). Returns 0, or -1 on bad arguments. */
int dlab_ring_init(dlab_ring_t *r, uint32_t capacity, const char *component, uint64_t cycles_per_sec);

/* Append an event; ev->seq is filled in. Returns 0, or -1 if the ring was full (counted in dropped). */
int dlab_ring_push(dlab_ring_t *r, const dlab_event_t *ev);

/* Take the oldest published event. Returns 1 if one was copied to *out, 0 if none is ready. Single consumer only. */
int dlab_ring_pop(dlab_ring_t *r, dlab_event_t *out);

/* Shared memory. Names look like "/dlab-estop-controller". */
dlab_ring_t *dlab_ring_create_shm(const char *name, uint32_t capacity, const char *component, uint64_t cycles_per_sec);
dlab_ring_t *dlab_ring_open_shm(const char *name);   /* NULL if absent or not ready yet */
void dlab_ring_close(dlab_ring_t *r);
int  dlab_ring_unlink(const char *name);

/* Shared-memory name for a component: "/dlab-<component>". */
int dlab_ring_prefix(char *buf, size_t len);
void dlab_ring_name(char *buf, size_t len, const char *component);

#endif /* DLAB_RING_H */
