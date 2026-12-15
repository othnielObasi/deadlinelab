/*
 * dlab-recorder - drains the components' recording rings into one file.
 *
 * Runs at low priority so it never competes with the workload. Start it
 * before the components: it refuses pre-existing rings in its namespace
 * and signals readiness with --ready PATH. It opens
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
 *                      [--poll-us N] [--priority N] [--cpu N] [--ready PATH] [--live]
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
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <signal.h>

#define MAX_COMPONENTS 64

/* Where shm_open() objects appear as files. */
#ifdef __QNXNTO__
#define SHM_DIR "/dev/shmem"
#else
#define SHM_DIR "/dev/shm"
#endif
static char g_prefix[32];

typedef struct {
    char name[DLAB_COMPONENT_MAX];
    char shm[64];
    dlab_ring_t *ring;
    uint64_t events;
} source_t;

/* Live status is an optional, bounded snapshot, not recording evidence.  A
   separate low-priority thread performs all sidecar I/O. The recorder only
   attempts a mutex try-lock and never waits for that thread or its disk I/O. */
typedef struct {
    char name[DLAB_COMPONENT_MAX];
    uint64_t events, dropped, queued;
    int opened;
} live_component_t;

typedef struct {
    uint64_t started_at, updated_at, sequence, events, dropped, queued;
    int nsrc, nopen, discovery_incomplete, discover, stopped, output_error;
    char label[128], session[17];
    live_component_t components[MAX_COMPONENTS];
} live_snapshot_t;

static pthread_mutex_t g_live_mutex = PTHREAD_MUTEX_INITIALIZER;
static live_snapshot_t g_live_snapshot;
static _Atomic uint64_t g_live_written;
static char g_live_path[4096];
static mode_t g_live_mode = 0600;

static int live_time_ms(uint64_t *out)
{
    struct timespec now;
    if (clock_gettime(CLOCK_REALTIME, &now) != 0 || now.tv_sec < 0) return -1;
    *out = (uint64_t)now.tv_sec * 1000u + (uint64_t)now.tv_nsec / 1000000u;
    return 0;
}

typedef struct { char data[32768]; size_t size; int bad; } live_json_t;

static void live_append(live_json_t *json, const char *format, ...)
{
    if (json->bad) return;
    va_list args;
    va_start(args, format);
    int n = vsnprintf(json->data + json->size, sizeof json->data - json->size, format, args);
    va_end(args);
    if (n < 0 || (size_t)n >= sizeof json->data - json->size) { json->bad = 1; return; }
    json->size += (size_t)n;
}

static void live_json_string(live_json_t *json, const char *value)
{
    live_append(json, "\"");
    for (const unsigned char *p = (const unsigned char *)value; *p && !json->bad; p++) {
        if (*p == '"' || *p == '\\') live_append(json, "\\%c", *p);
        else if (*p < 0x20) live_append(json, "\\u%04x", *p);
        else live_append(json, "%c", *p);
    }
    live_append(json, "\"");
}

static int live_write(const live_snapshot_t *s)
{
    live_json_t json = {0};
    live_append(&json, "{\"kind\":\"recording-live-status\",\"version\":1,\"source\":\"" DLAB_SOURCE "\",\"state\":");
    live_json_string(&json, s->stopped ? "stopped" : "recording");
    live_append(&json, ",\"label\":"); live_json_string(&json, s->label);
    live_append(&json, ",\"session\":"); live_json_string(&json, s->session);
    live_append(&json, ",\"started_at\":%" PRIu64 ",\"updated_at\":%" PRIu64 ",\"sequence\":%" PRIu64
                ",\"events\":%" PRIu64 ",\"dropped\":", s->started_at, s->updated_at, s->sequence, s->events);
    if (s->nopen) live_append(&json, "%" PRIu64, s->dropped); else live_append(&json, "null");
    live_append(&json, ",\"queued\":");
    if (s->nopen) live_append(&json, "%" PRIu64, s->queued); else live_append(&json, "null");
    live_append(&json, ",\"coverage\":\"%s\",\"discovery_incomplete\":%s,\"output_error\":%s,\"provisional\":true,\"components\":[",
                s->discover ? "discovery" : "expected", s->discovery_incomplete ? "true" : "false",
                s->output_error ? "true" : "false");
    for (int i = 0; i < s->nsrc; i++) {
        const live_component_t *c = &s->components[i];
        if (i) live_append(&json, ",");
        live_append(&json, "{\"name\":"); live_json_string(&json, c->name);
        live_append(&json, ",\"events\":%" PRIu64 ",\"dropped\":", c->events);
        if (c->opened) live_append(&json, "%" PRIu64, c->dropped); else live_append(&json, "null");
        live_append(&json, ",\"queued\":");
        if (c->opened) live_append(&json, "%" PRIu64, c->queued); else live_append(&json, "null");
        live_append(&json, ",\"opened\":%s}", c->opened ? "true" : "false");
    }
    live_append(&json, "]}\n");
    if (json.bad) return -1;
    char temp[sizeof g_live_path + 16];
    int n = snprintf(temp, sizeof temp, "%s.tmp.XXXXXX", g_live_path);
    if (n < 0 || (size_t)n >= sizeof temp) return -1;
    int fd = mkstemp(temp);
    if (fd < 0) return -1;
    /* A relay that can read the recording can also read its status. Never
       add permissions that the recording file itself does not have. */
    if (fchmod(fd, g_live_mode) != 0) { close(fd); unlink(temp); return -1; }
    size_t offset = 0;
    int bad = 0;
    while (offset < json.size) {
        ssize_t written = write(fd, json.data + offset, json.size - offset);
        if (written < 0 && errno == EINTR) continue;
        if (written <= 0) { bad = 1; break; }
        offset += (size_t)written;
    }
    if (close(fd) != 0) bad = 1;
    if (!bad && rename(temp, g_live_path) == 0) return 0;
    unlink(temp);
    return -1;
}

static void *live_worker(void *arg)
{
    (void)arg;
    uint64_t last = 0;
    const struct timespec nap = {0, 100000000L};
    for (;;) {
        live_snapshot_t copy;
        pthread_mutex_lock(&g_live_mutex);
        copy = g_live_snapshot;
        pthread_mutex_unlock(&g_live_mutex);
        if (copy.sequence != 0 && copy.sequence != last) {
            if (live_write(&copy) == 0) {
                last = copy.sequence;
                atomic_store_explicit(&g_live_written, last, memory_order_relaxed);
            }
        }
        nanosleep(&nap, NULL);
    }
    return NULL;
}

static uint64_t live_publish(const source_t *src, int nsrc, int discover, int incomplete, int stopped, int output_error)
{
    uint64_t now;
    if (live_time_ms(&now) != 0 || pthread_mutex_trylock(&g_live_mutex) != 0) return 0;
    live_snapshot_t *s = &g_live_snapshot;
    s->updated_at = now; s->sequence++; s->nsrc = nsrc;
    s->events = s->dropped = s->queued = 0; s->nopen = 0;
    s->discover = discover; s->discovery_incomplete = incomplete;
    s->stopped = stopped; s->output_error = output_error;
    for (int i = 0; i < nsrc; i++) {
        live_component_t *c = &s->components[i];
        snprintf(c->name, sizeof c->name, "%s", src[i].name);
        c->events = src[i].events;
        c->opened = src[i].ring != NULL;
        c->dropped = c->queued = 0;
        s->events += c->events;
        if (c->opened) {
            uint64_t head = atomic_load_explicit(&src[i].ring->head, memory_order_relaxed);
            uint64_t tail = atomic_load_explicit(&src[i].ring->tail, memory_order_relaxed);
            c->dropped = atomic_load_explicit(&src[i].ring->dropped, memory_order_relaxed);
            c->queued = head >= tail ? head - tail : 0;
            s->dropped += c->dropped; s->queued += c->queued; s->nopen++;
        }
    }
    uint64_t sequence = s->sequence;
    pthread_mutex_unlock(&g_live_mutex);
    return sequence;
}

static uint64_t live_stop(int output_error)
{
    uint64_t now;
    if (live_time_ms(&now) != 0 || pthread_mutex_trylock(&g_live_mutex) != 0) return 0;
    g_live_snapshot.updated_at = now;
    g_live_snapshot.stopped = 1;
    g_live_snapshot.output_error = output_error;
    uint64_t sequence = ++g_live_snapshot.sequence;
    pthread_mutex_unlock(&g_live_mutex);
    return sequence;
}

/* Reserve the sidecar without overwriting a previous recording's status. */
static int live_prepare(const char *outpath, const char *label, const char *session, const char *ready)
{
    if (!session || !*session || strlen(session) > 16 || strlen(label) >= sizeof g_live_snapshot.label) {
        fprintf(stderr, "dlab-recorder: --live requires a valid DLAB_SESSION and a label shorter than 128 bytes\n");
        return -1;
    }
    int n = snprintf(g_live_path, sizeof g_live_path, "%s.live.json", outpath);
    if (n < 0 || (size_t)n >= sizeof g_live_path || (ready && strcmp(ready, g_live_path) == 0)) {
        fprintf(stderr, "dlab-recorder: invalid live sidecar path\n");
        return -1;
    }
    if (live_time_ms(&g_live_snapshot.started_at) != 0) {
        fprintf(stderr, "dlab-recorder: cannot obtain a live status timestamp\n");
        return -1;
    }
    snprintf(g_live_snapshot.label, sizeof g_live_snapshot.label, "%s", label);
    snprintf(g_live_snapshot.session, sizeof g_live_snapshot.session, "%s", session);
    int fd = open(g_live_path, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) {
        fprintf(stderr, "dlab-recorder: cannot reserve live status %s: %s\n", g_live_path, strerror(errno));
        return -1;
    }
    if (close(fd) != 0) {
        unlink(g_live_path);
        fprintf(stderr, "dlab-recorder: cannot close live status reservation\n");
        return -1;
    }
    return 0;
}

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

/* --all: reject pre-existing namespace rings at startup; discover only
   this session's rings while the recorder runs. */
static void scan_rings(source_t *src, int *nsrc, int remove_stale, int *full_warned)
{
    DIR *dir = opendir(SHM_DIR);
    if (dir == NULL) { *full_warned = 1; return; }
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        const char *name = de->d_name;
        if (strncmp(name, g_prefix + 1, strlen(g_prefix + 1)) != 0) continue;
        const char *component = name + strlen(g_prefix + 1);
        if (*component == '\0' || strlen(component) >= DLAB_COMPONENT_MAX) continue;
        if (remove_stale) {
            fprintf(stderr, "dlab-recorder: ring %s already exists; choose a fresh DLAB_SESSION or clean it after stopping its producer\n", name);
            *full_warned = 1;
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

/* Explicit component lists cannot silently ignore a second producer whose
   colliding component was renamed <component>.<pid>. The producer truncates
   long component names to make room for that suffix, so match that rule too. */
static void scan_unlisted_copies(const source_t *src, int nsrc, int *incomplete)
{
    DIR *dir = opendir(SHM_DIR);
    if (dir == NULL) {
        if (!*incomplete) fprintf(stderr, "dlab-recorder: cannot inspect component rings: %s\n", strerror(errno));
        *incomplete = 1;
        return;
    }
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        const char *name = de->d_name;
        size_t prefix_len = strlen(g_prefix + 1);
        if (strncmp(name, g_prefix + 1, prefix_len) != 0) continue;
        const char *component = name + prefix_len;
        if (!*component || strlen(component) >= DLAB_COMPONENT_MAX) continue;
        int listed = 0;
        for (int i = 0; i < nsrc; i++) {
            if (strcmp(component, src[i].name) == 0) { listed = 1; break; }
        }
        if (listed) continue;
        const char *dot = strrchr(component, '.');
        if (!dot || !dot[1]) continue;
        const char *digit = dot + 1;
        while (*digit >= '0' && *digit <= '9') digit++;
        if (*digit) continue;
        size_t suffix_len = strlen(dot);
        if (suffix_len >= DLAB_COMPONENT_MAX) continue;
        for (int i = 0; i < nsrc; i++) {
            size_t keep = strlen(src[i].name);
            if (keep > DLAB_COMPONENT_MAX - 1 - suffix_len)
                keep = DLAB_COMPONENT_MAX - 1 - suffix_len;
            if ((size_t)(dot - component) == keep && strncmp(component, src[i].name, keep) == 0) {
                if (!*incomplete) fprintf(stderr, "dlab-recorder: unlisted duplicate producer %s; recording incomplete\n", component);
                *incomplete = 1;
                break;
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
    int live            = dlab_flag(argc, argv, "--live");
    int full_warned     = 0;
    if (dlab_ring_prefix(g_prefix, sizeof g_prefix) != 0) {
        fprintf(stderr, "dlab-recorder: invalid DLAB_SESSION (use 1..16 letters, digits or underscores)\n");
        return EXIT_FAILURE;
    }
    /* Hold an advisory lock for the lifetime of the recorder. The lock file
       is never unlinked: a crashed recorder releases its lock automatically. */
    char lock_path[80];
    snprintf(lock_path, sizeof lock_path, "/tmp/%srecorder.lock", g_prefix + 1);
    int lock_fd = open(lock_path, O_CREAT | O_RDWR, 0600);
    if (lock_fd == -1) { perror("dlab-recorder: session lock"); return EXIT_FAILURE; }
    struct flock lock = {0};
    lock.l_type = F_WRLCK;
    lock.l_whence = SEEK_SET;
    if (fcntl(lock_fd, F_SETLK, &lock) == -1) {
        fprintf(stderr, "dlab-recorder: session already in use or cannot be locked\n");
        close(lock_fd);
        return EXIT_FAILURE;
    }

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
        if (full_warned) return EXIT_FAILURE;
    } else {
        scan_unlisted_copies(src, nsrc, &full_warned);
        if (full_warned) return EXIT_FAILURE;
    }

    /* Never unlink an existing ring: the writer may still be alive. */
    for (int i = 0; i < nsrc; i++) {
        int fd = shm_open(src[i].shm, O_RDONLY, 0);
        if (fd >= 0) {
            close(fd);
            fprintf(stderr, "dlab-recorder: ring %s already exists; choose a fresh DLAB_SESSION\n", src[i].shm);
            return EXIT_FAILURE;
        }
        if (errno != ENOENT) {
            fprintf(stderr, "dlab-recorder: cannot inspect ring %s: %s\n", src[i].shm, strerror(errno));
            return EXIT_FAILURE;
        }
    }

    dlab_set_priority(priority);
    dlab_pin_cpu(cpu);
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);

    if (live && live_prepare(outpath, label, getenv("DLAB_SESSION"), ready) != 0)
        return EXIT_FAILURE;

    /* Lock regular output files before truncating them: two sessions must
       not silently overwrite or interleave each other's recording. */
    int output_fd = open(outpath, O_WRONLY | O_CREAT, 0666);
    if (output_fd < 0) {
        fprintf(stderr, "dlab-recorder: cannot write %s: %s\n", outpath, strerror(errno));
        if (live) unlink(g_live_path);
        return EXIT_FAILURE;
    }
    struct stat output_stat;
    if (fstat(output_fd, &output_stat) == -1) {
        fprintf(stderr, "dlab-recorder: cannot inspect %s: %s\n", outpath, strerror(errno));
        close(output_fd);
        if (live) unlink(g_live_path);
        return EXIT_FAILURE;
    }
    if (live && !S_ISREG(output_stat.st_mode)) {
        fprintf(stderr, "dlab-recorder: --live requires a regular recording file\n");
        close(output_fd);
        unlink(g_live_path);
        return EXIT_FAILURE;
    }
    if (live) g_live_mode = output_stat.st_mode & 0666;
    if (S_ISREG(output_stat.st_mode)) {
        struct flock output_lock = {0};
        output_lock.l_type = F_WRLCK;
        output_lock.l_whence = SEEK_SET;
        if (fcntl(output_fd, F_SETLK, &output_lock) == -1) {
            fprintf(stderr, "dlab-recorder: output %s is already in use or cannot be locked\n", outpath);
            close(output_fd);
            if (live) unlink(g_live_path);
            return EXIT_FAILURE;
        }
        if (ftruncate(output_fd, 0) == -1) {
            fprintf(stderr, "dlab-recorder: cannot truncate %s: %s\n", outpath, strerror(errno));
            close(output_fd);
            if (live) unlink(g_live_path);
            return EXIT_FAILURE;
        }
    }
    FILE *out = fdopen(output_fd, "w");
    if (out == NULL) {
        fprintf(stderr, "dlab-recorder: cannot write %s: %s\n", outpath, strerror(errno));
        close(output_fd);
        if (live) unlink(g_live_path);
        return EXIT_FAILURE;
    }
    fputs("{\"meta\":{\"kind\":\"recording\",\"version\":2,\"label\":", out);
    dlab_json_str(out, label);
    fprintf(out, ",\"cycles_per_sec\":%" PRIu64 ",\"payload_max\":%d,\"source\":\"" DLAB_SOURCE "\"",
            dlab_cycles_per_sec(), DLAB_CAPTURE_MAX);
    if (live) { fputs(",\"session\":", out); dlab_json_str(out, getenv("DLAB_SESSION")); }
    fputs(",\"components\":[", out);
    for (int i = 0; i < nsrc; i++) {
        if (i) fputc(',', out);
        dlab_json_str(out, src[i].name);
    }
    fprintf(out, "]%s}}\n", discover ? ",\"discover\":true" : "");
    if (fflush(out) != 0 && live) {
        fprintf(stderr, "dlab-recorder: cannot write recording metadata\n");
        fclose(out); unlink(g_live_path); return 4;
    }

    if (live) {
        pthread_t worker;
        pthread_attr_t attr;
        int err = pthread_attr_init(&attr);
        if (err != 0) {
            fprintf(stderr, "dlab-recorder: cannot configure live status worker\n");
            fclose(out); unlink(g_live_path); return EXIT_FAILURE;
        }
        err = pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        if (err == 0) err = pthread_attr_setstacksize(&attr, 256u * 1024u);
        if (err == 0) err = pthread_create(&worker, &attr, live_worker, NULL);
        pthread_attr_destroy(&attr);
        if (err != 0) {
            fprintf(stderr, "dlab-recorder: cannot start live status worker\n");
            fclose(out); unlink(g_live_path); return EXIT_FAILURE;
        }
        live_publish(src, nsrc, discover, full_warned, 0, ferror(out));
    }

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
    uint64_t live_every = (uint64_t)(1000000 / poll_us);
    if (live_every == 0) live_every = 1;
    for (uint64_t round = 0; !g_stop; round++) {
        if (round % scan_every == 0) {
            if (discover) scan_rings(src, &nsrc, 0, &full_warned);
            else scan_unlisted_copies(src, nsrc, &full_warned);
        }
        for (int i = 0; i < nsrc; i++) {
            drain(out, &src[i]);
        }
        if (live && round % live_every == 0) {
            /* Makes low-volume events visible to a separate relay. This extra
               flush can block on slow storage and may affect recording. */
            (void)fflush(out);
            live_publish(src, nsrc, discover, full_warned, 0, ferror(out));
        }
        nanosleep(&nap, NULL);
    }
    if (discover) {
        scan_rings(src, &nsrc, 0, &full_warned);   /* a program that started and ended since the last look */
    } else {
        scan_unlisted_copies(src, nsrc, &full_warned);
    }

    /* Final drain: give in-flight writes one more poll to publish. */
    for (int pass = 0; pass < 2; pass++) {
        for (int i = 0; i < nsrc; i++) {
            drain(out, &src[i]);
        }
        nanosleep(&nap, NULL);
    }
    if (live) live_publish(src, nsrc, discover, full_warned, 0, ferror(out));

    uint64_t total = 0, dropped_total = 0, unread_total = 0;
    int missing_components = discover && nsrc == 0;
    fprintf(out, "{\"summary\":{");
    for (int i = 0; i < nsrc; i++) {
        uint64_t dropped = 0, unread = 0;
        if (src[i].ring == NULL || src[i].events == 0) {
            fprintf(stderr, "dlab-recorder: component %s has no captured events\n", src[i].name);
            missing_components = 1;
        }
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
    if (full_warned) {
        /* A failed discovery pass or too many components means data may be
           missing even if each attached ring reports no drops. The reserved
           summary name exceeds the maximum legal component name. */
        if (nsrc) fputc(',', out);
        fputs("\"__dlab_recorder_discovery_incomplete__\":{\"events\":0,\"dropped\":0,\"unread\":0,\"opened\":false}", out);
    }
    fprintf(out, "}}\n");
    int write_failed = dlab_close_output(out, "dlab-recorder", outpath) != 0;
    if (live) {
        uint64_t last = live_stop(write_failed);
        const struct timespec pause = {0, 20000000L};
        for (int i = 0; last && i < 10 && atomic_load_explicit(&g_live_written, memory_order_relaxed) < last; i++)
            nanosleep(&pause, NULL);
    }
    fprintf(stderr, "dlab-recorder: %" PRIu64 " events, %" PRIu64 " dropped, %" PRIu64 " unread -> %s\n",
            total, dropped_total, unread_total, outpath);
    if (missing_components) fprintf(stderr, "dlab-recorder: recording incomplete: expected or discovered components have no events\n");
    if (ready != NULL) {
        unlink(ready);
    }
    if (write_failed) {
        return 4;
    }
    return dropped_total || unread_total || full_warned || missing_components ? 3 : EXIT_SUCCESS;
}
