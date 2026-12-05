/*
 * ring_producer.c - TEST-ONLY stand-in for an instrumented component, used
 * by the host test that runs dlab-recorder against a real second process.
 *
 * Usage: ring_producer <component> <messages per thread> <threads> [pause_us]
 * Needs DLAB_RECORD=1. Each MsgSend carries {thread, counter} so the test
 * can check every message arrived once and in order.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_ipc.h"
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

typedef struct { int thread; int count; int pause_us; } job_t;

static void *run(void *arg)
{
    job_t *j = arg;
    for (int i = 0; i < j->count; i++) {
        int32_t msg[2] = { j->thread, i };
        MsgSend(3, msg, sizeof msg, NULL, 0);
        if (j->pause_us > 0) usleep((useconds_t)j->pause_us);
    }
    return NULL;
}

int main(int argc, char **argv)
{
    if (argc != 4 && argc != 5) {
        fprintf(stderr, "usage: ring_producer <component> <messages per thread> <threads> [pause_us]\n");
        return 2;
    }
    if (dlab_rec_init(argv[1]) != 1) {
        fprintf(stderr, "ring_producer: recording did not start (is DLAB_RECORD=1?)\n");
        return 1;
    }
    int count = atoi(argv[2]), threads = atoi(argv[3]), pause_us = argc == 5 ? atoi(argv[4]) : 0;
    pthread_t th[16];
    job_t jobs[16];
    if (threads > 16) threads = 16;
    for (int t = 0; t < threads; t++) {
        jobs[t] = (job_t){ t, count, pause_us };
        pthread_create(&th[t], NULL, run, &jobs[t]);
    }
    for (int t = 0; t < threads; t++) pthread_join(th[t], NULL);
    dlab_rec_mark(1, -1);   /* end marker */
    return 0;
}
