/*
 * dlab-replay - re-create one recorded late stop on the target, many times.
 *
 * Takes the place of estop-sensor and dlab-fault. For each repetition it
 * sends the stop signal at an exact time and, from a second thread at
 * the recorded interference priority, re-creates the recorded CPU bursts
 * at their recorded offsets from that signal. The real controller, log
 * server and actuator run as usual, so a fix (for example priority
 * inheritance in the log server) is tested against the same failure.
 *
 * Both threads pin to the same CPU as the workload (--cpu), use absolute
 * clock_nanosleep deadlines, and log how late each wake-up was, because
 * a late wake-up changes the experiment and must be visible.
 *
 * Usage: dlab-replay --plan PATH [--cpu N] [--signal-priority N]
 *                    [--log PATH] [--dry-run]
 *
 * --dry-run prints the schedule and exits; it needs no running workload.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"
#include "dlab_plan.h"

typedef struct {
    const dlab_plan_t *plan;
    struct timespec start;     /* schedule time zero */
    int cpu;
    int64_t *burst_late_us;    /* per repetition: worst lateness of a burst start */
} hog_args_t;

static int64_t ts_us(const struct timespec *t)
{
    return (int64_t)t->tv_sec * 1000000 + t->tv_nsec / 1000;
}

static struct timespec at_us(const struct timespec *start, int64_t offset_us)
{
    struct timespec t = *start;
    dlab_timespec_add_ns(&t, (uint64_t)offset_us * 1000u);
    return t;
}

static void *hog_thread(void *arg)
{
    hog_args_t *h = arg;
    const dlab_plan_t *p = h->plan;
    /* A burst at the wrong priority or on another CPU re-creates a different
       failure, so stop rather than replay something else. */
    dlab_setup_or_exit("dlab-replay interference thread", p->bursts[0].priority, h->cpu);
    for (int r = 0; r < p->repeat; r++) {
        h->burst_late_us[r] = 0;
        for (int b = 0; b < p->nbursts; b++) {
            if (dlab_set_priority(p->bursts[b].priority) != 0) {
                fprintf(stderr, "dlab-replay: stopping: cannot set burst priority %d\n", p->bursts[b].priority);
                exit(EXIT_FAILURE);
            }
            struct timespec begin = at_us(&h->start, dlab_plan_burst_start_us(p, r, b));
            int64_t end_us = ts_us(&h->start) + dlab_plan_burst_end_us(p, r, b);
            clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &begin, NULL);
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            int64_t late = ts_us(&now) - ts_us(&begin);
            if (late > h->burst_late_us[r]) h->burst_late_us[r] = late;
            do {   /* occupy the CPU until the recorded end of the burst */
                clock_gettime(CLOCK_MONOTONIC, &now);
            } while (ts_us(&now) < end_us);
        }
    }
    return NULL;
}

static void print_schedule(const dlab_plan_t *p)
{
    printf("plan source=%s trial=%" PRId64 " repeat=%d spacing_us=%" PRId64 " first_signal_us=%" PRId64 "\n",
           p->source[0] ? p->source : "-", p->trial, p->repeat, p->spacing_us, dlab_plan_first_signal_us(p));
    for (int r = 0; r < p->repeat; r++) {
        printf("signal %d %" PRId64 "\n", r, dlab_plan_signal_at_us(p, r));
        for (int b = 0; b < p->nbursts; b++) {
            printf("burst %d %d %" PRId64 " %" PRId64 " %d\n", r, b,
                   dlab_plan_burst_start_us(p, r, b), dlab_plan_burst_end_us(p, r, b), p->bursts[b].priority);
        }
    }
}

int main(int argc, char **argv)
{
    const char *planpath = dlab_arg(argc, argv, "--plan", NULL);
    const char *logpath  = dlab_arg(argc, argv, "--log", DLAB_DIR "/replay-log.jsonl");
    int cpu              = DLAB_ARG_CPU();
    int signal_priority  = DLAB_ARG_RANGE("--signal-priority", "45", 1, 254);
    int dry_run          = dlab_flag(argc, argv, "--dry-run");

    if (planpath == NULL) {
        fprintf(stderr, "dlab-replay: give --plan PATH (made on the host with `dlab replay-plan`)\n");
        return EXIT_FAILURE;
    }
    static dlab_plan_t plan;
    char err[200];
    if (dlab_plan_load(planpath, &plan, err, sizeof err) != 0) {
        fprintf(stderr, "dlab-replay: %s: %s\n", planpath, err);
        return EXIT_FAILURE;
    }
    if (dry_run) {
        print_schedule(&plan);
        return EXIT_SUCCESS;
    }

    dlab_setup_or_exit("dlab-replay", signal_priority, cpu);
    dlab_rec_init("dlab-replay");
    int coid = dlab_connect("controller", 5000);
    if (coid == -1) {
        return EXIT_FAILURE;
    }

    int64_t *signal_late = calloc((size_t)plan.repeat, sizeof *signal_late);
    int64_t *burst_late  = calloc((size_t)plan.repeat, sizeof *burst_late);
    if (signal_late == NULL || burst_late == NULL) {
        fprintf(stderr, "dlab-replay: out of memory\n");
        return EXIT_FAILURE;
    }

    hog_args_t hog = { &plan, { 0, 0 }, cpu, burst_late };
    clock_gettime(CLOCK_MONOTONIC, &hog.start);
    dlab_timespec_add_ns(&hog.start, 100u * 1000000u);   /* let both threads settle */

    pthread_t hog_tid;
    int have_hog = plan.nbursts > 0;
    if (have_hog && pthread_create(&hog_tid, NULL, hog_thread, &hog) != 0) {
        fprintf(stderr, "dlab-replay: cannot start the interference thread\n");
        return EXIT_FAILURE;
    }

    for (int r = 0; r < plan.repeat; r++) {
        struct timespec when = at_us(&hog.start, dlab_plan_signal_at_us(&plan, r));
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &when, NULL);
        dlab_msg_t msg;
        memset(&msg, 0, sizeof msg);
        msg.type = DLAB_MSG_STOP_SIGNAL;
        msg.trial = (uint32_t)(r + 1);
        msg.t_signal = dlab_now();
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        signal_late[r] = ts_us(&now) - ts_us(&when);
        dlab_rec_mark(DLAB_MARK_TRIAL, r + 1);
        if (MsgSend(coid, &msg, sizeof msg, NULL, 0) == -1) {
            fprintf(stderr, "dlab-replay: MsgSend failed on repetition %d: %s\n", r + 1, strerror(errno));
            return EXIT_FAILURE;
        }
    }
    if (have_hog) {
        pthread_join(hog_tid, NULL);
    }
    dlab_send_shutdown(coid);

    FILE *log = fopen(logpath, "w");
    int64_t worst_signal = 0, worst_burst = 0;
    int log_ok = log != NULL;
    if (log == NULL) {
        fprintf(stderr, "dlab-replay: ERROR: cannot write %s: %s\n", logpath, strerror(errno));
    } else {
        fputs("{\"meta\":{\"kind\":\"replay-log\",\"source\":", log);
        dlab_json_str(log, plan.source);
        fprintf(log, ",\"trial\":%" PRId64 ",\"repeat\":%d}}\n", plan.trial, plan.repeat);
    }
    for (int r = 0; r < plan.repeat; r++) {
        if (signal_late[r] > worst_signal) worst_signal = signal_late[r];
        if (burst_late[r] > worst_burst) worst_burst = burst_late[r];
        if (log != NULL) {
            fprintf(log, "{\"rep\":%d,\"signal_late_us\":%" PRId64 ",\"burst_late_us\":%" PRId64 "}\n",
                    r + 1, signal_late[r], burst_late[r]);
        }
    }
    if (log != NULL && dlab_close_output(log, "dlab-replay", logpath) != 0) log_ok = 0;
    fprintf(stderr, "dlab-replay: %d repetitions of trial %" PRId64 "; worst wake-up lateness: signal %" PRId64
                    " us, burst %" PRId64 " us -> %s\n",
            plan.repeat, plan.trial, worst_signal, worst_burst, logpath);
    return log_ok ? EXIT_SUCCESS : EXIT_FAILURE;
}
