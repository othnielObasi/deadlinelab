/*
 * test_ring.c - unit tests for the lock-free recording ring (runs on Linux).
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_ring.h"
#include "check.h"

#include <pthread.h>
#include <stdlib.h>
#include <string.h>

static dlab_ring_t *make_ring(uint32_t cap)
{
    dlab_ring_t *r = calloc(1, dlab_ring_bytes(cap));
    CHECK(r != NULL);
    CHECK(dlab_ring_init(r, cap, "test", 1000000000ull) == 0);
    return r;
}

static dlab_event_t ev_with(int64_t id)
{
    dlab_event_t ev;
    memset(&ev, 0, sizeof ev);
    ev.kind = DLAB_EV_MARK;
    ev.id = id;
    return ev;
}

static void test_capacity_rounding(void)
{
    CHECK(dlab_ring_capacity(1) == 16);
    CHECK(dlab_ring_capacity(16) == 16);
    CHECK(dlab_ring_capacity(17) == 32);
    CHECK(dlab_ring_capacity(1u << 30) == (1u << 20));
    dlab_ring_t bad;
    CHECK(dlab_ring_init(&bad, 12, "x", 1) == -1);   /* not a power of two */
}

static void test_order_and_empty(void)
{
    dlab_ring_t *r = make_ring(16);
    dlab_event_t out;
    CHECK(dlab_ring_pop(r, &out) == 0);
    for (int i = 0; i < 10; i++) {
        dlab_event_t ev = ev_with(i);
        CHECK(dlab_ring_push(r, &ev) == 0);
    }
    for (int i = 0; i < 10; i++) {
        CHECK(dlab_ring_pop(r, &out) == 1);
        CHECK(out.id == i);
        CHECK(out.seq == (uint64_t)i);
    }
    CHECK(dlab_ring_pop(r, &out) == 0);
    free(r);
}

static void test_full_ring_drops_and_never_overwrites(void)
{
    dlab_ring_t *r = make_ring(16);
    for (int i = 0; i < 20; i++) {
        dlab_event_t ev = ev_with(i);
        int rc = dlab_ring_push(r, &ev);
        CHECK(rc == (i < 16 ? 0 : -1));
    }
    CHECK(atomic_load(&r->dropped) == 4);
    dlab_event_t out;
    for (int i = 0; i < 16; i++) {
        CHECK(dlab_ring_pop(r, &out) == 1);
        CHECK(out.id == i);   /* the oldest events survive; nothing was overwritten */
    }
    CHECK(dlab_ring_pop(r, &out) == 0);
    free(r);
}

static void test_wraps_around_many_times(void)
{
    dlab_ring_t *r = make_ring(16);
    dlab_event_t out;
    for (int i = 0; i < 16 * 1000; i++) {
        dlab_event_t ev = ev_with(i);
        CHECK(dlab_ring_push(r, &ev) == 0);
        CHECK(dlab_ring_pop(r, &out) == 1);
        CHECK(out.id == i && out.seq == (uint64_t)i);
    }
    CHECK(atomic_load(&r->dropped) == 0);
    free(r);
}

/* Several producer threads and one concurrent consumer. Every event that
   was not counted as dropped must arrive exactly once, in order per thread. */
#define PRODUCERS 4
#define PER_PRODUCER 200000

typedef struct { dlab_ring_t *r; int thread; int pushed; } prod_t;
static atomic_int g_done;

static void *producer(void *arg)
{
    prod_t *p = arg;
    for (int i = 0; i < PER_PRODUCER; i++) {
        dlab_event_t ev = ev_with(i);
        ev.tid = (uint32_t)p->thread;
        if (dlab_ring_push(p->r, &ev) == 0) p->pushed++;
    }
    atomic_fetch_add(&g_done, 1);
    return NULL;
}

static void run_concurrent(uint32_t cap, int expect_no_drops);

static void test_concurrent_producers(void)
{
    run_concurrent(1024, 0);              /* small ring: drops expected, all counted */
}

/* Regression test: with room for every event, nothing may be dropped.
   A stale head once made seq - tail wrap around and drop an event from a
   nearly empty ring. Repeated, because the race is rare. */
static void test_no_drops_when_ring_has_room(void)
{
    for (int i = 0; i < 20; i++) {
        run_concurrent(1u << 20, 1);
    }
}

static void run_concurrent(uint32_t cap, int expect_no_drops)
{
    atomic_store(&g_done, 0);
    dlab_ring_t *r = make_ring(cap);
    pthread_t th[PRODUCERS];
    prod_t args[PRODUCERS];
    for (int t = 0; t < PRODUCERS; t++) {
        args[t] = (prod_t){ r, t, 0 };
        CHECK(pthread_create(&th[t], NULL, producer, &args[t]) == 0);
    }
    int64_t last[PRODUCERS];
    int received[PRODUCERS] = { 0 };
    for (int t = 0; t < PRODUCERS; t++) last[t] = -1;
    uint64_t expect_seq = 0;
    dlab_event_t out;
    for (;;) {
        if (dlab_ring_pop(r, &out)) {
            CHECK(out.seq == expect_seq);        /* the consumer sees every claimed slot, in order */
            expect_seq++;
            CHECK(out.tid < PRODUCERS);
            CHECK(out.id > last[out.tid]);       /* per-thread order is preserved */
            last[out.tid] = out.id;
            received[out.tid]++;
        } else if (atomic_load(&g_done) == PRODUCERS && atomic_load(&r->tail) == atomic_load(&r->head)) {
            break;
        }
    }
    uint64_t pushed = 0, got = 0;
    for (int t = 0; t < PRODUCERS; t++) {
        pthread_join(th[t], NULL);
        CHECK(received[t] == args[t].pushed);
        pushed += (uint64_t)args[t].pushed;
        got += (uint64_t)received[t];
    }
    CHECK(got == pushed);
    CHECK(pushed + atomic_load(&r->dropped) == (uint64_t)PRODUCERS * PER_PRODUCER);
    if (expect_no_drops) {
        CHECK(atomic_load(&r->dropped) == 0);
    } else {
        printf("  concurrent: %llu events delivered, %llu dropped (ring of %u under load)\n",
               (unsigned long long)got, (unsigned long long)atomic_load(&r->dropped), cap);
    }
    free(r);
}

static void test_shared_memory_round_trip(void)
{
    const char *name = "/dlab-unit-test-ring";
    dlab_ring_t *w = dlab_ring_create_shm(name, 64, "shm-test", 123);
    CHECK(w != NULL);
    dlab_event_t ev = ev_with(42);
    CHECK(dlab_ring_push(w, &ev) == 0);
    dlab_ring_t *rd = dlab_ring_open_shm(name);
    CHECK(rd != NULL);
    CHECK(strcmp(rd->component, "shm-test") == 0 && rd->cycles_per_sec == 123);
    dlab_event_t out;
    CHECK(dlab_ring_pop(rd, &out) == 1 && out.id == 42);
    dlab_ring_close(rd);
    dlab_ring_close(w);
    CHECK(dlab_ring_unlink(name) == 0);
    CHECK(dlab_ring_open_shm(name) == NULL);   /* gone after unlink */
}

static void test_variable_slots(void)
{
    CHECK(dlab_ring_bytes(64) < dlab_ring_bytes_capture(64, 1024));
    CHECK(dlab_ring_bytes_capture(64, 47) == 0);
    CHECK(dlab_ring_bytes_capture(64, 1025) == 0);
    const char *name = "/dlab-unit-variable-ring";
    dlab_ring_t *w = dlab_ring_create_shm_capture(name, 16, "variable", 123, 257);
    CHECK(w != NULL);
    dlab_ring_t *r = dlab_ring_open_shm(name);
    CHECK(r != NULL);
    dlab_event_t ev = ev_with(42), out;
    ev.len = ev.full_len = 257;
    memset(ev.payload, 0xa5, ev.len);
    for (int i = 0; i < 100; ++i) {
        CHECK(dlab_ring_push(w, &ev) == 0);
        CHECK(dlab_ring_pop(r, &out) == 1);
        CHECK(out.len == 257 && out.seq == (uint64_t)i);
        CHECK(memcmp(out.payload, ev.payload, 257) == 0);
        CHECK(out.payload[257] == 0);
    }
    ev.len = ev.full_len = 258;
    CHECK(dlab_ring_push(w, &ev) == -1);
    CHECK(atomic_load(&w->dropped) == 1);
    dlab_ring_close(r);
    dlab_ring_close(w);
    CHECK(dlab_ring_unlink(name) == 0);
}

int main(void)
{
    RUN(test_variable_slots);
    RUN(test_capacity_rounding);
    RUN(test_order_and_empty);
    RUN(test_full_ring_drops_and_never_overwrites);
    RUN(test_wraps_around_many_times);
    RUN(test_concurrent_producers);
    RUN(test_no_drops_when_ring_has_room);
    RUN(test_shared_memory_round_trip);
    return report();
}
