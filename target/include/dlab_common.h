/*
 * dlab_common.h - shared helpers for DeadlineLab target programs (QNX 8.0).
 *
 * Every component is a separate process. They talk only through QNX
 * message passing (MsgSend / MsgReceive / MsgReply), which is what later
 * makes record-and-replay possible.
 *
 * Service discovery: each server creates a channel and publishes
 * "<pid> <chid>" to /tmp/dlab/<name>. Clients read that file and
 * ConnectAttach() to it. This keeps channel flags (for example
 * _NTO_CHF_FIXED_PRIORITY) fully under our control.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_COMMON_H
#define DLAB_COMMON_H

#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>

/* Message calls below and in every component go through the recording
   wrappers. Recording itself is off unless DLAB_RECORD=1 at run time. */
#include "dlab_ipc.h"

#define DLAB_DIR "/tmp/dlab"

/* ------------------------------------------------------------------ */
/* Message protocol                                                    */
/* ------------------------------------------------------------------ */

enum dlab_msg_type {
    DLAB_MSG_STOP_SIGNAL = 0x1001, /* sensor     -> controller */
    DLAB_MSG_LOG         = 0x1002, /* controller -> log-server */
    DLAB_MSG_STOP_CMD    = 0x1003, /* controller -> actuator   */
    DLAB_MSG_SHUTDOWN    = 0x10FF  /* any        -> server     */
};

/* Recording markers (dlab_rec_mark codes). */
enum dlab_mark_code {
    DLAB_MARK_TRIAL = 1   /* value = trial number, at the stop signal */
};

typedef struct {
    uint16_t type;       /* enum dlab_msg_type */
    uint16_t reserved;
    uint32_t trial;      /* trial number, assigned by the sensor */
    uint64_t t_signal;   /* ClockCycles() when the sensor raised the stop signal */
} dlab_msg_t;

/* ------------------------------------------------------------------ */
/* Timing                                                              */
/* ------------------------------------------------------------------ */

static inline uint64_t dlab_cycles_per_sec(void)
{
    return SYSPAGE_ENTRY(qtime)->cycles_per_sec;
}

static inline uint64_t dlab_now(void)
{
    return ClockCycles();
}

static inline double dlab_cycles_to_us(uint64_t cycles)
{
    return (double)cycles * 1e6 / (double)dlab_cycles_per_sec();
}

/* Busy-wait for us microseconds. Models CPU work, so it is pre-emptible. */
static inline void dlab_spin_us(uint32_t us)
{
    uint64_t end = dlab_now() + (uint64_t)us * dlab_cycles_per_sec() / 1000000u;
    while (dlab_now() < end) {
        /* spin */
    }
}

static inline void dlab_timespec_add_ns(struct timespec *ts, uint64_t ns)
{
    ts->tv_nsec += (long)(ns % 1000000000u);
    ts->tv_sec  += (time_t)(ns / 1000000000u);
    if (ts->tv_nsec >= 1000000000L) {
        ts->tv_nsec -= 1000000000L;
        ts->tv_sec  += 1;
    }
}

/* ------------------------------------------------------------------ */
/* Scheduling                                                          */
/* ------------------------------------------------------------------ */

static inline int dlab_set_priority(int priority)
{
    struct sched_param param;
    memset(&param, 0, sizeof param);
    param.sched_priority = priority;
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &param);
    if (rc != 0) {
        fprintf(stderr, "dlab: cannot set priority %d: %s\n", priority, strerror(rc));
    }
    return rc;
}

/* Where a file was produced. Only a build for QNX may say "qnx-target":
   the Linux test builds (against tests/qnx_stub) must never pass for
   measurements, so the host refuses to report what they write. */
#ifdef __QNXNTO__
#define DLAB_SOURCE "qnx-target"
#else
#define DLAB_SOURCE "linux-test-build"
#endif

/* _NTO_TCTL_RUNMASK takes a 32-bit mask, so only CPUs 0-31 can be named. */
#define DLAB_MAX_CPU 32

/* Pin the calling thread to one CPU. cpu < 0 leaves it unpinned. */
static inline int dlab_pin_cpu(int cpu)
{
    if (cpu < 0) {
        return 0;
    }
    if (cpu >= DLAB_MAX_CPU) {
        fprintf(stderr, "dlab: cannot pin to cpu %d: only cpus 0-%d are supported\n", cpu, DLAB_MAX_CPU - 1);
        return -1;
    }
    if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)(1u << cpu)) == -1) {
        fprintf(stderr, "dlab: cannot pin to cpu %d: %s\n", cpu, strerror(errno));
        return -1;
    }
    return 0;
}

/* Set priority and CPU, or stop. A run that silently kept the default
   priority or ran on another CPU would measure a different experiment
   and still label its results as measured on QNX. */
static inline void dlab_setup_or_exit(const char *who, int priority, int cpu)
{
    if (dlab_set_priority(priority) != 0 || dlab_pin_cpu(cpu) != 0) {
        fprintf(stderr, "%s: stopping: the run would not match its scheduling settings (run as root?)\n", who);
        exit(EXIT_FAILURE);
    }
}

/* Close a results file and report any write error (a full disk, say):
   a truncated results file must never look like a complete one. */
static inline int dlab_close_output(FILE *f, const char *who, const char *path)
{
    int bad = ferror(f);
    if (fclose(f) != 0) bad = 1;
    if (bad) {
        fprintf(stderr, "%s: ERROR: could not write all of %s; the file is incomplete\n", who, path);
        return -1;
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* Service discovery                                                   */
/* ------------------------------------------------------------------ */

static inline int dlab_publish(const char *name, int chid)
{
    char path[256];
    snprintf(path, sizeof path, "%s/%s", DLAB_DIR, name);
    FILE *f = fopen(path, "w");
    if (f == NULL) {
        fprintf(stderr, "dlab: cannot publish %s: %s\n", path, strerror(errno));
        return -1;
    }
    fprintf(f, "%d %d\n", (int)getpid(), chid);
    fclose(f);
    return 0;
}

/* Connect to a published service, retrying while it starts up. */
static inline int dlab_connect(const char *name, int timeout_ms)
{
    char path[256];
    snprintf(path, sizeof path, "%s/%s", DLAB_DIR, name);
    for (int waited = 0; waited <= timeout_ms; waited += 50) {
        FILE *f = fopen(path, "r");
        if (f != NULL) {
            int pid = 0, chid = 0;
            int n = fscanf(f, "%d %d", &pid, &chid);
            fclose(f);
            if (n == 2) {
                int coid = ConnectAttach(0, pid, chid, _NTO_SIDE_CHANNEL, 0);
                if (coid != -1) {
                    return coid;
                }
            }
        }
        usleep(50 * 1000);
    }
    fprintf(stderr, "dlab: cannot connect to %s within %d ms\n", name, timeout_ms);
    return -1;
}

static inline void dlab_send_shutdown(int coid)
{
    dlab_msg_t msg;
    memset(&msg, 0, sizeof msg);
    msg.type = DLAB_MSG_SHUTDOWN;
    MsgSend(coid, &msg, sizeof msg, NULL, 0);
}

/* ------------------------------------------------------------------ */
/* Tiny argument helper: --key value                                   */
/* ------------------------------------------------------------------ */

static inline const char *dlab_arg(int argc, char **argv, const char *key, const char *fallback)
{
    for (int i = 1; i < argc - 1; i++) {
        if (strcmp(argv[i], key) == 0) {
            return argv[i + 1];
        }
    }
    return fallback;
}

static inline int dlab_flag(int argc, char **argv, const char *key)
{
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], key) == 0) {
            return 1;
        }
    }
    return 0;
}

/* Whole-number option in [min, max]. A typo such as "--period-ms 1O" must
   stop the program with a message, not silently become 0. */
static inline int dlab_arg_int(int argc, char **argv, const char *key, const char *fallback,
                               long min, long max)
{
    const char *text = dlab_arg(argc, argv, key, fallback);
    char *end = NULL;
    errno = 0;
    long v = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || v < min || v > max) {
        fprintf(stderr, "%s: %s must be a whole number from %ld to %ld (got '%s')\n",
                argv[0], key, min, max, text);
        exit(2);
    }
    return (int)v;
}

#define DLAB_ARG_INT(key, def)              dlab_arg_int(argc, argv, (key), (def), -2147483647L - 1, 2147483647L)
#define DLAB_ARG_RANGE(key, def, min, max)  dlab_arg_int(argc, argv, (key), (def), (min), (max))
#define DLAB_ARG_CPU()                      DLAB_ARG_RANGE("--cpu", "-1", -1, DLAB_MAX_CPU - 1)

/* Write s as a JSON string, quotes included. Labels come from the command
   line, so they may hold quotes, backslashes or control characters. */
static inline void dlab_json_str(FILE *out, const char *s)
{
    fputc('"', out);
    for (const unsigned char *p = (const unsigned char *)s; *p != '\0'; p++) {
        if (*p == '"' || *p == '\\') {
            fputc('\\', out);
            fputc(*p, out);
        } else if (*p < 0x20) {
            fprintf(out, "\\u%04x", *p);
        } else {
            fputc(*p, out);
        }
    }
    fputc('"', out);
}

#endif /* DLAB_COMMON_H */
