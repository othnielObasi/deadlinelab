/*
 * dlab-recorder - drains the components' recording rings into one file.
 *
 * Runs at low priority so it never competes with the workload. Start it
 * before the components: it first removes any ring left behind by an
 * earlier run (otherwise it could attach to that dead ring and miss the
 * new one), then signals readiness with --ready PATH. It opens
 * each component's ring as soon as that component starts, copies events
 * out every --poll-us microseconds, and on SIGINT or SIGTERM does a final
 * drain, writes a summary (events and drops per component), and removes
 * the shared memory.
 *
 * Output: JSON lines.
 *   {"meta": {...}}                                         first line
 *   {"c":"estop-controller","seq":12,"t":123,"pid":7,"tid":1,
 *    "k":"send","id":3,"st":0,"len":16,"full":16,"p":"0110..."}
 *   {"summary": {"estop-controller": {"events":N,"dropped":D,"unread":U,"opened":true}}}
 *
 * unread counts events a component claimed but never finished writing
 * (for example, it was killed mid-write); they are missing from the file.
 *
 * Exit codes: 0 complete; 3 events were lost (dropped or unread);
 * 4 the output file could not be fully written.
 *
 * Usage: dlab-recorder (--components a,b,c | --all) [--out PATH] [--label TEXT]
 *                      [--poll-us N] [--priority N] [--cpu N] [--ready PATH]
 *
 * --all records every program that starts recording, with no list: it
 * watches the shared-memory folder (/dev/shmem on QNX) for new rings.
 * Use it with the preload library to record a whole system unchanged.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"
#include "dlab_ring.h"

#include <dirent.h>
#include <signal.h>

#define MAX_COMPONENTS 64

/* Where shm_open() objects appear as files. */
#ifdef __QNXNTO__
#define SHM_DIR "/dev/shmem"
#else
#define SHM_DIR "/dev/shm"
#endif
#define RING_PREFIX "dlab-"

typedef struct {
    char name[DLAB_COMPONENT_MAX];
    char shm[64];
    dlab_ring_t *ring;
    uint64_t events;
} source_t;

static volatile sig_atomic_t g_stop;

static void on_signal(int sig)
{
    (void)sig;
    g_stop = 1;
}

static const char *kind_name(uint16_t kind)
{
    switch (kind) {
    case DLAB_EV_SEND:      return "send";
    case DLAB_EV_SEND_DONE: return "send_done";
    case DLAB_EV_RECEIVE:   return "receive";
    case DLAB_EV_REPLY:     return "reply";
    case DLAB_EV_PULSE:     return "pulse";
    case DLAB_EV_MARK:      return "mark";
    case DLAB_EV_NAME_OPEN: return "name_open";
    case DLAB_EV_ATTACH: return "attach";
    case DLAB_EV_DETACH: return "detach";
    case DLAB_EV_OPEN:      return "open";
    default:                return "unknown";
    }
}

static void write_event(FILE *out, const source_t *src, const dlab_event_t *ev)
{
    static const char hex[] = "0123456789abcdef";
    char payload[DLAB_CAPTURE_MAX * 2 + 1];
    uint16_t len = ev->len > DLAB_CAPTURE_MAX ? DLAB_CAPTURE_MAX : ev->len;
    for (uint16_t i = 0; i < len; i++) {
        payload[2 * i] = hex[ev->payload[i] >> 4];
        payload[2 * i + 1] = hex[ev->payload[i] & 0xF];
    }
    payload[2 * len] = '\0';
    fputs("{\"c\":", out);
    dlab_json_str(out, src->name);
    fprintf(out,
            ",\"seq\":%" PRIu64 ",\"t\":%" PRIu64 ",\"pid\":%u,\"tid\":%u,\"k\":\"%s\","
            "\"id\":%" PRId64 ",\"st\":%" PRId64 ",\"len\":%u,\"full\":%u,\"p\":\"%s\",\"priority\":%d,\"policy\":%d}\n",
            ev->seq, ev->t, ev->pid, ev->tid, kind_name(ev->kind),
            ev->id, ev->status, (unsigned)len, ev->full_len, payload, ev->sender_priority, ev->sender_policy);
}

static int drain(FILE *out, source_t *src)
{
    if (src->ring == NULL) {
        src->ring = dlab_ring_open_shm(src->shm);
        if (src->ring == NULL) {
            return 0;
        }
    }
    dlab_event_t ev;
    int n = 0;
    while (dlab_ring_pop(src->ring, &ev)) {
        write_event(out, src, &ev);
        src->events++;
        n++;
    }
    return n;
}

/* Add a component unless it is already listed. -1 if the list is full. */
static int add_source(source_t *src, int *nsrc, const char *name)
{
    for (int i = 0; i < *nsrc; i++) {
        if (strcmp(src[i].name, name) == 0) return 0;
    }
    if (*nsrc == MAX_COMPONENTS) return -1;
    memset(&src[*nsrc], 0, sizeof src[*nsrc]);
    snprintf(src[*nsrc].name, sizeof src[*nsrc].name, "%s", name);
    dlab_ring_name(src[*nsrc].shm, sizeof src[*nsrc].shm, name);
    (*nsrc)++;
    return 1;
}

/* --all: for each ring in the shared-memory folder, either remove it (at
   start-up: it is left from an earlier run) or start recording it. */
static void scan_rings(source_t *src, int *nsrc, int remove_stale, int *full_warned)
{
    DIR *dir = opendir(SHM_DIR);
    if (dir == NULL) return;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        const char *name = de->d_name;
        if (strncmp(name, RING_PREFIX, strlen(RING_PREFIX)) != 0) continue;
        const char *component = name + strlen(RING_PREFIX);
        if (*component == '\0' || strlen(component) >= DLAB_COMPONENT_MAX) continue;
        if (remove_stale) {
            char shm[64];
            dlab_ring_name(shm, sizeof shm, component);
            if (dlab_ring_unlink(shm) == 0) {
                fprintf(stderr, "dlab-recorder: removed a stale ring %s left by an earlier run\n", shm);
            }
        } else {
            int added = add_source(src, nsrc, component);
            if (added == 1) {
                fprintf(stderr, "dlab-recorder: recording %s\n", component);
            } else if (added == -1 && !*full_warned) {
                fprintf(stderr, "dlab-recorder: WARNING: more than %d programs are recording; the rest are not\n",
                        MAX_COMPONENTS);
                *full_warned = 1;
            }
        }
    }
    closedir(dir);
}

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    const char *list    = dlab_arg(argc, argv, "--components", "");
    const char *outpath = dlab_arg(argc, argv, "--out", DLAB_DIR "/recording.dlr");
    const char *label   = dlab_arg(argc, argv, "--label", "unlabelled");
    int poll_us         = DLAB_ARG_RANGE("--poll-us", "2000", 100, 999999);
    int priority        = DLAB_ARG_RANGE("--priority", "8", 1, 254);
    int cpu             = DLAB_ARG_CPU();
    const char *ready   = dlab_arg(argc, argv, "--ready", NULL);
    int discover        = dlab_flag(argc, argv, "--all");
    int full_warned     = 0;

    source_t src[MAX_COMPONENTS];
    int nsrc = 0;
    char buf[512];
    strncpy(buf, list, sizeof buf - 1);
    buf[sizeof buf - 1] = '\0';
    if (strlen(list) >= sizeof buf) {
        fprintf(stderr, "dlab-recorder: --components is too long\n");
        return EXIT_FAILURE;
    }
    for (char *tok = strtok(buf, ","); tok != NULL; tok = strtok(NULL, ",")) {
        /* Never drop a component silently: its events would be missing
           from a recording that otherwise looks complete. */
        if (nsrc == MAX_COMPONENTS) {
            fprintf(stderr, "dlab-recorder: at most %d components can be recorded\n", MAX_COMPONENTS);
            return EXIT_FAILURE;
        }
        if (strlen(tok) >= DLAB_COMPONENT_MAX) {
            fprintf(stderr, "dlab-recorder: component name '%s' is longer than %d characters\n", tok, DLAB_COMPONENT_MAX - 1);
            return EXIT_FAILURE;
        }
        memset(&src[nsrc], 0, sizeof src[nsrc]);
        strncpy(src[nsrc].name, tok, sizeof src[nsrc].name - 1);
        dlab_ring_name(src[nsrc].shm, sizeof src[nsrc].shm, tok);
        nsrc++;
    }
    if (nsrc == 0 && !discover) {
        fprintf(stderr, "dlab-recorder: give --components (for example estop-sensor,estop-controller) or --all\n");
        return EXIT_FAILURE;
    }
    if (discover) {
        scan_rings(src, &nsrc, 1, &full_warned);
    }

    /* A ring left by an earlier run (its recorder was killed, say) would look
       valid; attaching to it would record stale events and miss the new run. */
    for (int i = 0; i < nsrc; i++) {
        if (dlab_ring_unlink(src[i].shm) == 0) {
            fprintf(stderr, "dlab-recorder: removed a stale ring %s left by an earlier run\n", src[i].shm);
        }
    }

    dlab_set_priority(priority);
    dlab_pin_cpu(cpu);
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);

    FILE *out = fopen(outpath, "w");
    if (out == NULL) {
        fprintf(stderr, "dlab-recorder: cannot write %s: %s\n", outpath, strerror(errno));
        return EXIT_FAILURE;
    }
    fputs("{\"meta\":{\"kind\":\"recording\",\"version\":2,\"label\":", out);
    dlab_json_str(out, label);
    fprintf(out, ",\"cycles_per_sec\":%" PRIu64 ",\"payload_max\":%d,\"source\":\"" DLAB_SOURCE "\",\"components\":[",
            dlab_cycles_per_sec(), DLAB_CAPTURE_MAX);
    for (int i = 0; i < nsrc; i++) {
        if (i) fputc(',', out);
        dlab_json_str(out, src[i].name);
    }
    fprintf(out, "]%s}}\n", discover ? ",\"discover\":true" : "");
    fflush(out);

    if (ready != NULL) {   /* tell the run script it may start the components */
        FILE *rf = fopen(ready, "w");
        if (rf == NULL) {
            fprintf(stderr, "dlab-recorder: cannot write %s: %s\n", ready, strerror(errno));
            return EXIT_FAILURE;
        }
        fprintf(rf, "%d\n", (int)getpid());
        fclose(rf);
    }

    struct timespec nap = { 0, (long)poll_us * 1000L };
    int scan_every = poll_us >= 50000 ? 1 : 50000 / poll_us;   /* look for new programs about every 50 ms */
    for (int round = 0; !g_stop; round++) {
        if (discover && round % scan_every == 0) {
            scan_rings(src, &nsrc, 0, &full_warned);
        }
        for (int i = 0; i < nsrc; i++) {
            drain(out, &src[i]);
        }
        nanosleep(&nap, NULL);
    }
    if (discover) {
        scan_rings(src, &nsrc, 0, &full_warned);   /* a program that started and ended since the last look */
    }

    /* Final drain: give in-flight writes one more poll to publish. */
    for (int pass = 0; pass < 2; pass++) {
        for (int i = 0; i < nsrc; i++) {
            drain(out, &src[i]);
        }
        nanosleep(&nap, NULL);
    }

    uint64_t total = 0, dropped_total = 0, unread_total = 0;
    fprintf(out, "{\"summary\":{");
    for (int i = 0; i < nsrc; i++) {
        uint64_t dropped = 0, unread = 0;
        if (src[i].ring != NULL) {
            dropped = atomic_load(&src[i].ring->dropped);
            unread = atomic_load(&src[i].ring->head) - atomic_load(&src[i].ring->tail);
        }
        if (i) fputc(',', out);
        dlab_json_str(out, src[i].name);
        fprintf(out, ":{\"events\":%" PRIu64 ",\"dropped\":%" PRIu64 ",\"unread\":%" PRIu64 ",\"opened\":%s}",
                src[i].events, dropped, unread, src[i].ring ? "true" : "false");
        total += src[i].events;
        dropped_total += dropped;
        unread_total += unread;
        if (src[i].ring != NULL) {
            dlab_ring_close(src[i].ring);
            dlab_ring_unlink(src[i].shm);
        }
    }
    fprintf(out, "}}\n");
    int write_failed = dlab_close_output(out, "dlab-recorder", outpath) != 0;
    fprintf(stderr, "dlab-recorder: %" PRIu64 " events, %" PRIu64 " dropped, %" PRIu64 " unread -> %s\n",
            total, dropped_total, unread_total, outpath);
    if (ready != NULL) {
        unlink(ready);
    }
    if (write_failed) {
        return 4;
    }
    return dropped_total || unread_total ? 3 : EXIT_SUCCESS;   /* exit 3 flags a lossy recording */
}
