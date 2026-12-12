/*
 * dlab-fault - interference injector (Phase 1: CPU hog).
 *
 * Every period, with a given probability, it busy-spins for a burst at
 * a set priority, starting at a random phase within the period. The
 * random sequence comes from a seeded generator, so the same seed gives
 * the same schedule. Every burst is logged with ClockCycles()
 * timestamps so recordings can later hold the interference alongside
 * the messages.
 *
 * Usage: dlab-fault [--priority N] [--cpu N] [--period-ms N] [--burst-us N]
 *                   [--probability-ppm N] [--seed N] [--duration-s N] [--log PATH]
 *
 * probability-ppm is parts per million per period (10000 = 1%).
 *
 * A burst may run past the end of its period (phase + burst_us > period).
 * The next period then starts late and its sleep returns at once, so two
 * bursts can come back to back. The random sequence is still fixed by the
 * seed; only the spacing in time changes. Every burst's real start and
 * end are logged, and replay plans use those, not the nominal schedule.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"

typedef struct {
    uint64_t t_start;
    uint64_t t_end;
} burst_t;

/* xorshift64*: small, fast and fully deterministic for a given seed. */
static uint64_t rng_state;

static uint64_t rng_next(void)
{
    rng_state ^= rng_state >> 12;
    rng_state ^= rng_state << 25;
    rng_state ^= rng_state >> 27;
    return rng_state * 2685821657736338717ULL;
}

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    int priority        = DLAB_ARG_RANGE("--priority", "30", 1, 254);
    int cpu             = DLAB_ARG_CPU();
    int period_ms       = DLAB_ARG_RANGE("--period-ms", "10", 1, 10000);
    int burst_us        = DLAB_ARG_RANGE("--burst-us", "6000", 0, 10000000);
    int probability_ppm = DLAB_ARG_RANGE("--probability-ppm", "10000", 0, 1000000);
    int seed            = DLAB_ARG_INT("--seed", "42");
    int duration_s      = DLAB_ARG_RANGE("--duration-s", "120", 1, 86400);
    const char *logpath = dlab_arg(argc, argv, "--log", DLAB_DIR "/faults.jsonl");

    rng_state = (uint64_t)seed * (uint64_t)0x9E3779B97F4A7C15ULL + 1u;

    dlab_setup_or_exit("dlab-fault", priority, cpu);

    int periods = duration_s * 1000 / period_ms;
    burst_t *bursts = calloc((size_t)periods, sizeof *bursts);
    if (bursts == NULL) {
        fprintf(stderr, "dlab-fault: out of memory\n");
        return EXIT_FAILURE;
    }

    struct timespec period_start;
    clock_gettime(CLOCK_MONOTONIC, &period_start);

    int count = 0;
    for (int p = 0; p < periods; p++) {
        uint64_t roll  = rng_next() % 1000000u;
        uint64_t phase = rng_next() % ((uint64_t)period_ms * 1000u); /* microseconds */

        if (roll < (uint64_t)probability_ppm) {
            struct timespec start = period_start;
            dlab_timespec_add_ns(&start, phase * 1000u);
            clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &start, NULL);

            bursts[count].t_start = dlab_now();
            dlab_spin_us((uint32_t)burst_us);
            bursts[count].t_end = dlab_now();
            count++;
        }
        dlab_timespec_add_ns(&period_start, (uint64_t)period_ms * 1000000u);
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &period_start, NULL);
    }

    FILE *out = fopen(logpath, "w");
    if (out == NULL) {
        fprintf(stderr, "dlab-fault: cannot write %s: %s\n", logpath, strerror(errno));
        return EXIT_FAILURE;
    }
    fprintf(out,
            "{\"meta\":{\"fault\":\"cpu_hog\",\"priority\":%d,\"burst_us\":%d,\"probability_ppm\":%d,"
            "\"seed\":%d,\"cycles_per_sec\":%" PRIu64 "}}\n",
            priority, burst_us, probability_ppm, seed, dlab_cycles_per_sec());
    for (int i = 0; i < count; i++) {
        fprintf(out, "{\"action\":\"cpu_hog_burst\",\"t_start\":%" PRIu64 ",\"t_end\":%" PRIu64 "}\n",
                bursts[i].t_start, bursts[i].t_end);
    }
    int write_failed = dlab_close_output(out, "dlab-fault", logpath) != 0;

    fprintf(stderr, "dlab-fault: %d bursts of %d us at priority %d -> %s\n",
            count, burst_us, priority, logpath);
    free(bursts);
    return write_failed ? EXIT_FAILURE : EXIT_SUCCESS;
}
