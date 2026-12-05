/*
 * dlab_plan.c - replay plan parser and schedule maths. See dlab_plan.h.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_plan.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MIN_GAP_US 1000            /* quiet time required between repetitions */
#define MAX_OFFSET_US 10000000LL   /* bursts lie within 10 s of the signal */
#define MAX_SPACING_US 60000000LL  /* and repetitions are at most 60 s apart, so no schedule maths can overflow */

static int fail(char *err, size_t errlen, int line, const char *msg)
{
    if (err != NULL && errlen > 0) {
        if (line > 0) {
            snprintf(err, errlen, "line %d: %s", line, msg);
        } else {
            snprintf(err, errlen, "%s", msg);
        }
    }
    return -1;
}

static int cmp_burst(const void *a, const void *b)
{
    const dlab_plan_burst_t *x = a, *y = b;
    return (x->start_us > y->start_us) - (x->start_us < y->start_us);
}

/* Sort bursts and merge overlapping ones (the merged burst takes the higher priority). */
static void normalise(dlab_plan_t *p)
{
    qsort(p->bursts, (size_t)p->nbursts, sizeof p->bursts[0], cmp_burst);
    int out = 0;
    for (int i = 0; i < p->nbursts; i++) {
        if (out > 0 && p->bursts[i].start_us <= p->bursts[out - 1].end_us) {
            dlab_plan_burst_t *last = &p->bursts[out - 1];
            if (p->bursts[i].end_us > last->end_us) last->end_us = p->bursts[i].end_us;
            if (p->bursts[i].priority > last->priority) last->priority = p->bursts[i].priority;
        } else {
            p->bursts[out++] = p->bursts[i];
        }
    }
    p->nbursts = out;
}

static int validate(dlab_plan_t *p, char *err, size_t errlen)
{
    if (p->version != 1) return fail(err, errlen, 0, "not a version 1 replay plan (first line must be: dlab-replay-plan 1)");
    if (p->deadline_us <= 0 || p->deadline_us > MAX_OFFSET_US) return fail(err, errlen, 0, "deadline_us must be between 1 and 10000000");
    if (p->repeat < 1 || p->repeat > 100000) return fail(err, errlen, 0, "repeat must be between 1 and 100000");
    if (p->spacing_us <= 0 || p->spacing_us > MAX_SPACING_US) return fail(err, errlen, 0, "spacing_us must be between 1 and 60000000");
    if (p->lead_us < 0 || p->lead_us > MAX_OFFSET_US) return fail(err, errlen, 0, "lead_us must be between 0 and 10000000");
    if (p->trial < 0) return fail(err, errlen, 0, "trial must not be negative");
    normalise(p);
    int64_t earliest = 0, latest = 2 * p->deadline_us;   /* the stop must have time to complete */
    for (int i = 0; i < p->nbursts; i++) {
        if (p->bursts[i].start_us < earliest) earliest = p->bursts[i].start_us;
        if (p->bursts[i].end_us > latest) latest = p->bursts[i].end_us;
    }
    if (p->spacing_us < latest - earliest + MIN_GAP_US) {
        char msg[160];
        snprintf(msg, sizeof msg, "spacing_us %" PRId64 " is too short: repetitions would overlap (need at least %" PRId64 ")",
                 p->spacing_us, latest - earliest + MIN_GAP_US);
        return fail(err, errlen, 0, msg);
    }
    return 0;
}

int dlab_plan_parse(const char *text, dlab_plan_t *p, char *err, size_t errlen)
{
    memset(p, 0, sizeof *p);
    p->version = 0;
    p->lead_us = 2000;
    p->repeat = 0;
    int line_no = 0;
    const char *cur = text;
    while (cur != NULL && *cur != '\0') {
        const char *nl = strchr(cur, '\n');
        size_t len = nl ? (size_t)(nl - cur) : strlen(cur);
        char line[256];
        line_no++;
        if (len >= sizeof line) return fail(err, errlen, line_no, "line too long");
        memcpy(line, cur, len);
        line[len] = '\0';
        cur = nl ? nl + 1 : NULL;

        char *s = line;
        while (*s == ' ' || *s == '\t' || *s == '\r') s++;
        char *end = s + strlen(s);
        while (end > s && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\r')) *--end = '\0';
        if (*s == '\0' || *s == '#') continue;

        char key[32];
        int consumed = 0;
        if (sscanf(s, "%31s %n", key, &consumed) != 1) return fail(err, errlen, line_no, "cannot read keyword");
        const char *rest = s + consumed;
        int64_t a = 0, b = 0;
        int prio = 0, extra = 0;

        if (strcmp(key, "dlab-replay-plan") == 0) {
            if (sscanf(rest, "%d %n", &p->version, &extra) != 1 || rest[extra] != '\0') return fail(err, errlen, line_no, "expected: dlab-replay-plan 1");
        } else if (strcmp(key, "source") == 0) {
            if (sscanf(rest, "%63s %n", p->source, &extra) != 1 || rest[extra] != '\0') return fail(err, errlen, line_no, "expected: source <run label>");
        } else if (strcmp(key, "burst") == 0) {
            if (sscanf(rest, "%" SCNd64 " %" SCNd64 " %d %n", &a, &b, &prio, &extra) != 3 || rest[extra] != '\0')
                return fail(err, errlen, line_no, "expected: burst <start_us> <end_us> <priority>");
            if (b <= a) return fail(err, errlen, line_no, "burst must end after it starts");
            if (a < -MAX_OFFSET_US || b > MAX_OFFSET_US) return fail(err, errlen, line_no, "burst must lie within 10 s of the signal");
            if (prio < 1 || prio > 254) return fail(err, errlen, line_no, "burst priority must be between 1 and 254");
            if (p->nbursts >= DLAB_PLAN_MAX_BURSTS) return fail(err, errlen, line_no, "too many bursts");
            p->bursts[p->nbursts].start_us = a;
            p->bursts[p->nbursts].end_us = b;
            p->bursts[p->nbursts].priority = prio;
            p->nbursts++;
        } else if (strcmp(key, "recorded_response_us") == 0) {
            /* Informational: what the stop took when it was recorded. The host checks it. */
            double v = 0;
            if (sscanf(rest, "%lf %n", &v, &extra) != 1 || rest[extra] != '\0' || !(v >= 0))
                return fail(err, errlen, line_no, "expected: recorded_response_us <microseconds>");
            p->recorded_response_us = v;
        } else {
            int64_t *dst = strcmp(key, "trial") == 0       ? &p->trial
                         : strcmp(key, "deadline_us") == 0 ? &p->deadline_us
                         : strcmp(key, "spacing_us") == 0  ? &p->spacing_us
                         : strcmp(key, "lead_us") == 0     ? &p->lead_us
                         : strcmp(key, "repeat") == 0      ? &a
                         : NULL;
            if (dst == NULL) {
                char msg[64];
                snprintf(msg, sizeof msg, "unknown keyword '%s'", key);
                return fail(err, errlen, line_no, msg);
            }
            if (sscanf(rest, "%" SCNd64 " %n", dst, &extra) != 1 || rest[extra] != '\0') return fail(err, errlen, line_no, "expected a whole number");
            if (dst == &a) {
                /* Range-check before narrowing, so 4294967301 cannot wrap to 5. */
                if (a < 1 || a > 100000) return fail(err, errlen, line_no, "repeat must be between 1 and 100000");
                p->repeat = (int)a;
            }
        }
    }
    return validate(p, err, errlen);
}

int dlab_plan_load(const char *path, dlab_plan_t *p, char *err, size_t errlen)
{
    FILE *f = fopen(path, "r");
    if (f == NULL) return fail(err, errlen, 0, "cannot open plan file");
    char text[16384];
    size_t n = fread(text, 1, sizeof text, f);
    int too_big = n == sizeof text;   /* a file of exactly sizeof text - 1 bytes still fits */
    fclose(f);
    if (too_big) return fail(err, errlen, 0, "plan file is too large");
    text[n] = '\0';
    return dlab_plan_parse(text, p, err, errlen);
}

int64_t dlab_plan_first_signal_us(const dlab_plan_t *p)
{
    int64_t first = p->lead_us;
    for (int i = 0; i < p->nbursts; i++) {
        if (-p->bursts[i].start_us > first) first = -p->bursts[i].start_us;
    }
    return first;
}

int64_t dlab_plan_signal_at_us(const dlab_plan_t *p, int r)
{
    return dlab_plan_first_signal_us(p) + (int64_t)r * p->spacing_us;
}

int64_t dlab_plan_burst_start_us(const dlab_plan_t *p, int r, int b)
{
    return dlab_plan_signal_at_us(p, r) + p->bursts[b].start_us;
}

int64_t dlab_plan_burst_end_us(const dlab_plan_t *p, int r, int b)
{
    return dlab_plan_signal_at_us(p, r) + p->bursts[b].end_us;
}
