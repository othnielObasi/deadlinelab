/*
 * dlab_ring.c - lock-free event ring in shared memory. See dlab_ring.h.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_ring.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

/* The ring is shared between processes, so its atomics must not use locks. */
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2, "64-bit atomics must be lock-free for a shared-memory ring");

size_t dlab_ring_bytes(uint32_t capacity)
{
    return sizeof(dlab_ring_t) + (size_t)capacity * sizeof(dlab_slot_t);
}

uint32_t dlab_ring_capacity(uint32_t requested)
{
    uint32_t cap = 16;
    while (cap < requested && cap < (1u << 20)) {
        cap <<= 1;
    }
    return cap;
}

int dlab_ring_init(dlab_ring_t *r, uint32_t capacity, const char *component, uint64_t cycles_per_sec)
{
    if (r == NULL || capacity < 2 || (capacity & (capacity - 1)) != 0) {
        return -1;
    }
    atomic_store_explicit(&r->magic, 0, memory_order_relaxed);
    r->version = DLAB_RING_VERSION;
    r->capacity = capacity;
    r->slot_size = (uint32_t)sizeof(dlab_slot_t);
    r->cycles_per_sec = cycles_per_sec;
    memset(r->component, 0, sizeof r->component);
    if (component != NULL) {
        strncpy(r->component, component, sizeof r->component - 1);
    }
    atomic_store_explicit(&r->head, 0, memory_order_relaxed);
    atomic_store_explicit(&r->tail, 0, memory_order_relaxed);
    atomic_store_explicit(&r->dropped, 0, memory_order_relaxed);
    for (uint32_t i = 0; i < capacity; i++) {
        /* ready = seq + 1 of the last write; slot i first holds seq i, so start below any valid value. */
        atomic_store_explicit(&r->slots[i].ready, 0, memory_order_relaxed);
    }
    atomic_store_explicit(&r->magic, DLAB_RING_MAGIC, memory_order_release);
    return 0;
}

int dlab_ring_push(dlab_ring_t *r, const dlab_event_t *ev)
{
    const uint64_t cap = r->capacity;
    uint64_t seq = atomic_load_explicit(&r->head, memory_order_relaxed);
    for (;;) {
        uint64_t tail = atomic_load_explicit(&r->tail, memory_order_acquire);
        if ((int64_t)(seq - tail) < 0) {
            /* Our copy of head is stale: other producers and the consumer have
               moved past it. Unsigned seq - tail would wrap to a huge number and
               look like a full ring, so reload instead of dropping. */
            seq = atomic_load_explicit(&r->head, memory_order_relaxed);
            continue;
        }
        if (seq - tail >= cap) {
            atomic_fetch_add_explicit(&r->dropped, 1, memory_order_relaxed);
            return -1;
        }
        /* Claim seq only if nobody else has; on failure seq is reloaded. */
        if (atomic_compare_exchange_weak_explicit(&r->head, &seq, seq + 1,
                                                  memory_order_acq_rel, memory_order_relaxed)) {
            break;
        }
    }
    dlab_slot_t *slot = &r->slots[seq & (cap - 1)];
    slot->ev = *ev;
    slot->ev.seq = seq;
    atomic_store_explicit(&slot->ready, seq + 1, memory_order_release);
    return 0;
}

int dlab_ring_pop(dlab_ring_t *r, dlab_event_t *out)
{
    uint64_t tail = atomic_load_explicit(&r->tail, memory_order_relaxed);
    uint64_t head = atomic_load_explicit(&r->head, memory_order_acquire);
    if (tail == head) {
        return 0;
    }
    dlab_slot_t *slot = &r->slots[tail & (r->capacity - 1)];
    if (atomic_load_explicit(&slot->ready, memory_order_acquire) != tail + 1) {
        return 0;   /* claimed by a producer but not yet written: try again later */
    }
    *out = slot->ev;
    atomic_store_explicit(&r->tail, tail + 1, memory_order_release);
    return 1;
}

void dlab_ring_name(char *buf, size_t len, const char *component)
{
    snprintf(buf, len, "/dlab-%s", component);
}

dlab_ring_t *dlab_ring_create_shm(const char *name, uint32_t capacity, const char *component, uint64_t cycles_per_sec)
{
    size_t bytes = dlab_ring_bytes(capacity);
    shm_unlink(name);   /* a stale ring from an earlier run must not be reused */
    int fd = shm_open(name, O_RDWR | O_CREAT | O_EXCL, 0600);
    if (fd == -1) {
        return NULL;
    }
    if (ftruncate(fd, (off_t)bytes) == -1) {
        int saved = errno;
        close(fd);
        shm_unlink(name);
        errno = saved;
        return NULL;
    }
    void *mem = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (mem == MAP_FAILED) {
        shm_unlink(name);
        return NULL;
    }
    dlab_ring_t *r = mem;
    if (dlab_ring_init(r, capacity, component, cycles_per_sec) != 0) {
        munmap(mem, bytes);
        shm_unlink(name);
        errno = EINVAL;
        return NULL;
    }
    return r;
}

dlab_ring_t *dlab_ring_open_shm(const char *name)
{
    int fd = shm_open(name, O_RDWR, 0);
    if (fd == -1) {
        return NULL;
    }
    struct stat st;
    if (fstat(fd, &st) == -1 || (size_t)st.st_size < sizeof(dlab_ring_t)) {
        close(fd);
        return NULL;
    }
    size_t bytes = (size_t)st.st_size;
    void *mem = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (mem == MAP_FAILED) {
        return NULL;
    }
    dlab_ring_t *r = mem;
    if (atomic_load_explicit(&r->magic, memory_order_acquire) != DLAB_RING_MAGIC
        || r->version != DLAB_RING_VERSION
        || r->slot_size != sizeof(dlab_slot_t)
        || r->capacity < 2 || (r->capacity & (r->capacity - 1)) != 0
        || dlab_ring_bytes(r->capacity) > bytes) {
        munmap(mem, bytes);
        return NULL;   /* not ready yet, or built by an incompatible version */
    }
    return r;
}

void dlab_ring_close(dlab_ring_t *r)
{
    if (r != NULL) {
        munmap(r, dlab_ring_bytes(r->capacity));
    }
}

int dlab_ring_unlink(const char *name)
{
    return shm_unlink(name);
}
