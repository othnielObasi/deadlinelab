/*
 * dlab_plan.h - replay plans: re-create one recorded late stop, many times.
 *
 * A plan holds the stop signal (at offset 0) and the interference bursts
 * recorded around it, as microsecond offsets from the signal. dlab-replay
 * repeats that pattern `repeat` times, `spacing_us` apart.
 *
 * File format (written by `dlab replay-plan` on the host):
 *
 *   dlab-replay-plan 1
 *   source estop-fixed
 *   trial 5281
 *   deadline_us 5000
 *   repeat 100
 *   spacing_us 50000
 *   lead_us 2000
 *   recorded_response_us 5940.2   optional: the response when recorded
 *   burst -340 5660 30          start_us end_us priority, relative to the signal
 *
 * Blank lines and lines starting with # are ignored. Portable C: the
 * parser and schedule maths are unit-tested on Linux.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_PLAN_H
#define DLAB_PLAN_H

#include <stddef.h>
#include <stdint.h>

#define DLAB_PLAN_MAX_BURSTS 64

typedef struct {
    int64_t start_us;   /* relative to the stop signal; may be negative */
    int64_t end_us;
    int     priority;
} dlab_plan_burst_t;

typedef struct {
    int     version;
    char    source[64];
    int64_t trial;
    int64_t deadline_us;
    int     repeat;
    int64_t spacing_us;
    int64_t lead_us;
    double  recorded_response_us;   /* 0 if the plan does not say */
    int     nbursts;
    dlab_plan_burst_t bursts[DLAB_PLAN_MAX_BURSTS];   /* sorted by start, overlaps merged */
} dlab_plan_t;

/* Load and validate. Returns 0, or -1 with a message in err. */
int dlab_plan_load(const char *path, dlab_plan_t *plan, char *err, size_t errlen);
int dlab_plan_parse(const char *text, dlab_plan_t *plan, char *err, size_t errlen);

/* Offset from schedule start to the first stop signal: at least lead_us,
   and late enough that the earliest burst starts at or after time 0. */
int64_t dlab_plan_first_signal_us(const dlab_plan_t *plan);

/* Offsets from schedule start for repetition r (0-based). */
int64_t dlab_plan_signal_at_us(const dlab_plan_t *plan, int r);
int64_t dlab_plan_burst_start_us(const dlab_plan_t *plan, int r, int b);
int64_t dlab_plan_burst_end_us(const dlab_plan_t *plan, int r, int b);

#endif /* DLAB_PLAN_H */
