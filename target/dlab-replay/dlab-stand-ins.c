/* SPDX-License-Identifier: Apache-2.0 */
#define _QNX_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>
#define DLAB_IPC_NO_REDIRECT
#include "../include/dlab_common.h"

#define PEERS 8
#define OPERATIONS 64
#define RULES 64
#define PAYLOAD 1024
#define SECOND UINT64_C(1000000000)
#define PROTOCOL "DLAB-STAND-IN-1"
#define EVIDENCE_PROTOCOL "DLAB-STAND-IN-2"

#ifdef __QNXNTO__
#define EVIDENCE_TIMER "high-resolution"
#else
#define EVIDENCE_TIMER "clock_nanosleep"
#endif

struct bytes { size_t size; unsigned char data[PAYLOAD]; };
struct reply { uint32_t state; struct bytes request, response; int valid; };
struct rule { size_t service; uint32_t state, next; int status; uint64_t service_ns; struct bytes request, response; };
struct operation {
    size_t sender, service;
    uint64_t offset, actual, duration, wake;
    long status;
    struct bytes request;
    struct reply reply;
};
struct sender { int policy, priority, cpu, coids[PEERS], failed; pthread_t thread; };
struct service {
    uint32_t state;
    int channel, failed, policy, priority, cpu, state_mode;
    size_t count, index, workers, created, received, completed, active;
    pthread_t threads[PEERS];
    pthread_mutex_t mutex;
};

static struct sender senders[PEERS];
static struct service services[PEERS];
static struct rule rules[RULES];
static struct operation operations[OPERATIONS];
static size_t sender_count, service_count, operation_count, rule_count;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static size_t ready_count, server_ready_count;
static int released, cancelled;
static uint64_t start;
static int evidence_mode;
static char run_id[129], scenario_id[65], arm[65], plan_sha256[65], config_sha256[65];

static int tokens(char *line, size_t capacity, char **fields, size_t count)
{
    char *cursor;
    if (!fgets(line, capacity, stdin) || !strchr(line, '\n'))
        return -1;
    char *word = strtok_r(line, " \n", &cursor);
    for (size_t i = 0; i < count; ++i) {
        if (!word)
            return -1;
        fields[i] = word;
        word = strtok_r(NULL, " \n", &cursor);
    }
    return word ? -1 : 0;
}

static int optional_tokens(char *line, size_t capacity, char **fields, size_t min, size_t max)
{
    char *cursor;
    if (!fgets(line, capacity, stdin) || !strchr(line, '\n')) return -1;
    char *word = strtok_r(line, " \n", &cursor);
    size_t count = 0;
    while (word && count < max) {
        fields[count++] = word;
        word = strtok_r(NULL, " \n", &cursor);
    }
    return word || count < min ? -1 : (int)count;
}

static int number(const char *word, uint64_t max, uint64_t *value)
{
    if (!*word || strspn(word, "0123456789") != strlen(word))
        return -1;
    errno = 0;
    uintmax_t n = strtoumax(word, NULL, 10);
    if (errno || n > max)
        return -1;
    *value = (uint64_t)n;
    return 0;
}

static int hex(const char *word, struct bytes *bytes)
{
    static const char digits[] = "0123456789abcdef";
    size_t length = strcmp(word, "-") ? strlen(word) : 0;
    if (length % 2 || length > 2 * PAYLOAD)
        return -1;
    bytes->size = length / 2;
    for (size_t i = 0; i < length; i += 2) {
        const char *hi = strchr(digits, word[i]), *lo = strchr(digits, word[i + 1]);
        if (!hi || !lo)
            return -1;
        bytes->data[i / 2] = (unsigned char)(16 * (hi - digits) + (lo - digits));
    }
    return 0;
}

static int same(const struct bytes *a, const struct bytes *b)
{
    return a->size == b->size && memcmp(a->data, b->data, a->size) == 0;
}

static int identifier(const char *value, size_t max)
{
    size_t length = strlen(value);
    if (!length || length > max || !strchr("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", value[0]))
        return -1;
    return strspn(value, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") == length ? 0 : -1;
}

static int digest(const char *value)
{
    return strlen(value) == 64 && strspn(value, "0123456789abcdef") == 64 ? 0 : -1;
}

static int read_request(void)
{
    char line[4 * PAYLOAD + 512], *field[10];
    uint64_t a, b, c, d;
    if (tokens(line, sizeof(line), field, evidence_mode ? 10 : 5) ||
        strcmp(field[0], evidence_mode ? EVIDENCE_PROTOCOL : PROTOCOL) ||
        number(field[1], PEERS, &a) || number(field[2], PEERS, &b) ||
        number(field[3], OPERATIONS, &c) || number(field[4], RULES, &d) || !a || !b || !c || !d)
        return -1;
    if (evidence_mode) {
        if (identifier(field[5], 128) || identifier(field[6], 64) || identifier(field[7], 64) ||
            digest(field[8]) || digest(field[9]))
            return -1;
        strcpy(run_id, field[5]);
        strcpy(scenario_id, field[6]);
        strcpy(arm, field[7]);
        strcpy(plan_sha256, field[8]);
        strcpy(config_sha256, field[9]);
    }
    sender_count = a; service_count = b; operation_count = c; rule_count = d;
    for (size_t i = 0; i < sender_count; ++i) {
        int n = optional_tokens(line, sizeof(line), field, 2, 3);
        uint64_t cpu;
        if (n < 0 || number(field[0], INT_MAX, &a) || number(field[1], INT_MAX, &b) ||
            (n == 3 && number(field[2], 31, &cpu)))
            return -1;
        senders[i].policy = (int)a;
        senders[i].priority = (int)b;
        senders[i].cpu = n == 3 ? (int)cpu : -1;
        for (size_t j = 0; j < service_count; ++j)
            senders[i].coids[j] = -1;
    }
    for (size_t i = 0; i < service_count; ++i) {
        int n = optional_tokens(line, sizeof(line), field, 1, 6);
        uint64_t policy, priority, cpu, mode = 0;
        if ((n != 1 && n != 2 && n != 3 && n != 5 && n != 6) || number(field[0], INT_MAX, &a)) return -1;
        if ((n == 3 && number(field[2], 1, &mode)) || (n == 6 && number(field[5], 1, &mode))) return -1;
        services[i].state_mode = (int)mode;
        b = 1;
        if (n >= 2 && (number(field[1], PEERS, &b) || !b)) return -1;
        services[i].policy = -1;
        if (n == 5 || n == 6) {
            if (number(field[2], INT_MAX, &policy) || number(field[3], 255, &priority) ||
                !priority || number(field[4], 31, &cpu)) return -1;
            services[i].policy = (int)policy;
            services[i].priority = (int)priority;
            services[i].cpu = (int)cpu;
        }
        services[i].workers = b;
        services[i].index = i;
        services[i].state = (uint32_t)a;
        services[i].channel = -1;
    }
    for (size_t i = 0; i < rule_count; ++i) {
        struct rule *rule = &rules[i];
        int n = optional_tokens(line, sizeof(line), field, 6, 7);
        if (n < 0 || number(field[0], service_count - 1, &a) ||
            number(field[1], INT_MAX, &b) || number(field[2], INT_MAX, &c) || number(field[3], INT_MAX, &d) ||
            hex(field[4], &rule->request) || hex(field[5], &rule->response) ||
            (n == 7 && number(field[6], 50 * 1000 * 1000, &rule->service_ns)))
            return -1;
        rule->service = a; rule->state = (uint32_t)b; rule->next = (uint32_t)c; rule->status = (int)d;
        for (size_t j = 0; j < i; ++j)
            if (rules[j].service == a && rules[j].state == b && same(&rules[j].request, &rule->request))
                return -1;
    }
    uint64_t previous[PEERS] = {0};
    unsigned used_senders = 0;
    for (size_t i = 0; i < operation_count; ++i) {
        struct operation *op = &operations[i];
        if (tokens(line, sizeof(line), field, 4) || number(field[0], sender_count - 1, &a) ||
            number(field[1], service_count - 1, &b) || number(field[2], 5 * SECOND, &op->offset) ||
            op->offset < previous[a] || hex(field[3], &op->request))
            return -1;
        previous[a] = op->offset;
        op->sender = a; op->service = b;
        ++services[b].count;
        used_senders |= 1u << a;
    }
    for (size_t i = 0; i < service_count; ++i)
        if (!services[i].count)
            return -1;
    return used_senders == (1u << sender_count) - 1 && getchar() == EOF && feof(stdin) ? 0 : -1;
}

static int time_ns(uint64_t *value)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now))
        return -1;
    *value = (uint64_t)now.tv_sec * SECOND + (uint64_t)now.tv_nsec;
    return 0;
}

static const struct rule *transition(const struct service *service, const struct bytes *request)
{
    for (size_t i = 0; i < rule_count; ++i)
        if (rules[i].service == service->index && rules[i].state == service->state && same(&rules[i].request, request))
            return &rules[i];
    return NULL;
}

static void *serve(void *arg)
{
    struct service *service = arg;
    int setup_failed = 0;
    if (service->policy >= 0) {
        struct sched_param priority = { .sched_priority = service->priority };
        setup_failed = pthread_setschedparam(pthread_self(), service->policy, &priority) != 0;
#ifdef __QNXNTO__
        unsigned mask = 1u << service->cpu;
        if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)mask) == -1) setup_failed = 1;
#else
        setup_failed = 1;
#endif
    }
    pthread_mutex_lock(&gate);
    cancelled |= setup_failed;
    ++server_ready_count;
    pthread_cond_broadcast(&ready);
    while (!released) pthread_cond_wait(&ready, &gate);
    int skip = cancelled;
    pthread_mutex_unlock(&gate);
    if (skip) return NULL;
    for (;;) {
        struct bytes request;
        struct _msg_info info;
        uint64_t limit = 8 * SECOND;
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &limit, NULL) == -1) break;
        rcvid_t rcvid = MsgReceive(service->channel, &request, sizeof(request), &info);
        if (rcvid == -1) {
            pthread_mutex_lock(&service->mutex);
            int finished = service->received == service->count;
            pthread_mutex_unlock(&service->mutex);
            if (finished) return NULL;
            break;
        }
        if (rcvid <= 0 || info.pid != getpid() || (size_t)info.msglen != sizeof(request) || request.size > PAYLOAD) break;
        pthread_mutex_lock(&service->mutex);
        const struct rule *rule = transition(service, &request);
        if (!rule || service->received >= service->count) {
            pthread_mutex_unlock(&service->mutex);
            MsgError(rcvid, EINVAL);
            break;
        }
        ++service->received;
        ++service->active;
        service->state = rule->next;
        uint32_t observed_state = service->state_mode ? (uint32_t)service->active : service->state;
        struct reply reply = { .state = observed_state, .request = request, .response = rule->response, .valid = 1 };
        pthread_mutex_unlock(&service->mutex);
        uint64_t begin, now;
        if (time_ns(&begin)) break;
        do {
            if (time_ns(&now) || now < begin) goto failure;
        } while (now - begin < rule->service_ns);
        pthread_mutex_lock(&service->mutex);
        --service->active;
        pthread_mutex_unlock(&service->mutex);
        if (MsgReply(rcvid, rule->status, &reply, sizeof(reply)) == -1) break;
        pthread_mutex_lock(&service->mutex);
        int finished = ++service->completed == service->count;
        pthread_mutex_unlock(&service->mutex);
        if (finished) return NULL;
    }
failure:
    pthread_mutex_lock(&service->mutex);
    service->failed = 1;
    pthread_mutex_unlock(&service->mutex);
    return NULL;
}

/* A timer and private pulse channel belong to one sender thread. */
struct waker {
#ifdef __QNXNTO__
    int channel, connection, timer_created;
    timer_t timer;
#endif
    int unused;
};

static int waker_close(struct waker *w)
{
#ifdef __QNXNTO__
    int failed = 0;
    if (w->timer_created && timer_delete(w->timer) == -1) failed = 1;
    if (w->connection != -1 && ConnectDetach(w->connection) == -1) failed = 1;
    if (w->channel != -1 && ChannelDestroy(w->channel) == -1) failed = 1;
    return failed ? -1 : 0;
#else
    (void)w;
    return 0;
#endif
}

static int waker_init(struct waker *w)
{
#ifdef __QNXNTO__
    w->channel = -1;
    w->connection = -1;
    w->timer_created = 0;
    w->channel = ChannelCreate(_NTO_CHF_PRIVATE | _NTO_CHF_FIXED_PRIORITY);
    if (w->channel == -1) return -1;
    w->connection = ConnectAttach(0, getpid(), w->channel, _NTO_SIDE_CHANNEL, 0);
    if (w->connection == -1) goto failure;
    struct sigevent event;
    SIGEV_PULSE_INIT(&event, w->connection, SIGEV_PULSE_PRIO_INHERIT, _PULSE_CODE_MINAVAIL, 0);
    if (timer_create(CLOCK_MONOTONIC, &event, &w->timer) == -1) goto failure;
    w->timer_created = 1;
    struct itimerspec tolerance = {0};
    tolerance.it_value.tv_nsec = 1;
    if (timer_settime(w->timer, TIMER_TOLERANCE, &tolerance, NULL) == -1) goto failure;
    return 0;
failure: {
    int saved_errno = errno;
    waker_close(w);
    errno = saved_errno;
    return -1;
}
#else
    (void)w;
    return 0;
#endif
}

static int waker_wait(struct waker *w, const struct timespec *deadline)
{
#ifdef __QNXNTO__
    struct itimerspec setting = {0};
    setting.it_value = *deadline;
    if (timer_settime(w->timer, TIMER_ABSTIME, &setting, NULL) == -1) return -1;
    struct _pulse pulse;
    uint64_t limit = 8 * SECOND;
    int rc;
    do {
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &limit, NULL) == -1) return -1;
        rc = MsgReceivePulse(w->channel, &pulse, sizeof pulse, NULL);
    } while (rc == -1 && errno == EINTR);
    if (rc == -1 || pulse.code != _PULSE_CODE_MINAVAIL) return -1;
    return 0;
#else
    (void)w;
    int error;
    do {
        error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, deadline, NULL);
    } while (error == EINTR);
    return error ? -1 : 0;
#endif
}

static int send_operation(struct sender *sender, struct operation *op, struct waker *waker)
{
    uint64_t target = start + op->offset, before, after, limit = 100 * 1000 * 1000;
    struct timespec deadline = { (time_t)(target / SECOND), (long)(target % SECOND) };
    int error;
    if (evidence_mode) {
        uint64_t wake;
        if (waker_wait(waker, &deadline) || time_ns(&wake) || wake < start)
            return -1;
        op->wake = wake - start;
        error = 0;
    } else {
        do {
            error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL);
        } while (error == EINTR);
    }
    if (error || time_ns(&before) || before < start ||
        TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &limit, NULL) == -1)
        return -1;
    op->status = MsgSend(sender->coids[op->service], &op->request, sizeof(op->request), &op->reply, sizeof(op->reply));
    if (op->status < 0 || time_ns(&after) || after < before || !op->reply.valid ||
        op->reply.request.size > PAYLOAD || op->reply.response.size > PAYLOAD)
        return -1;
    op->actual = before - start;
    op->duration = after - before;
    return 0;
}

static void *send_messages(void *arg)
{
    struct sender *sender = arg;
    int policy;
    struct sched_param configured;
    int bad_schedule = pthread_getschedparam(pthread_self(), &policy, &configured) ||
        policy != sender->policy || configured.sched_priority != sender->priority;
    if (sender->cpu >= 0) {
#ifdef __QNXNTO__
        unsigned mask = 1u << sender->cpu;
        if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)mask) == -1) bad_schedule = 1;
#else
        bad_schedule = 1;
#endif
    }
    struct waker waker = {0};
    int timer_ok = !evidence_mode || waker_init(&waker) == 0;
    if (!timer_ok)
        fprintf(stderr, "dlab-isolated-replay: cannot set up sender high-resolution timer: %s\n", strerror(errno));
    pthread_mutex_lock(&gate);
    cancelled |= bad_schedule || !timer_ok;
    ++ready_count;
    pthread_cond_broadcast(&ready);
    while (!released)
        pthread_cond_wait(&ready, &gate);
    int skip = cancelled;
    pthread_mutex_unlock(&gate);
    if (!skip)
        for (size_t i = 0; i < operation_count; ++i)
            if (operations[i].sender == (size_t)(sender - senders) && send_operation(sender, &operations[i], &waker)) {
                sender->failed = 1;
                break;
            }
    if (evidence_mode && timer_ok && waker_close(&waker))
        sender->failed = 1;
    return NULL;
}

static int start_sender(struct sender *sender)
{
    pthread_attr_t attr;
    struct sched_param schedule = { .sched_priority = sender->priority };
    if (pthread_attr_init(&attr))
        return -1;
    int result = pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED) ||
        pthread_attr_setschedpolicy(&attr, sender->policy) || pthread_attr_setschedparam(&attr, &schedule) ||
        pthread_create(&sender->thread, &attr, send_messages, sender);
    pthread_attr_destroy(&attr);
    return result;
}

static int execute(void)
{
    size_t service_threads = 0, sender_threads = 0, service_mutexes = 0;
    int failed = 0;
    for (size_t i = 0; i < service_count; ++i) {
        if (pthread_mutex_init(&services[i].mutex, NULL)) goto cleanup;
        ++service_mutexes;
        services[i].channel = ChannelCreate(_NTO_CHF_PRIVATE);
        if (services[i].channel == -1)
            goto cleanup;
    }
    for (size_t i = 0; i < operation_count; ++i) {
        struct operation *op = &operations[i];
        int *coid = &senders[op->sender].coids[op->service];
        if (*coid == -1) {
            *coid = ConnectAttach(0, getpid(), services[op->service].channel, _NTO_SIDE_CHANNEL, 0);
            if (*coid == -1)
                goto cleanup;
        }
    }
    for (size_t i = 0; i < service_count; ++i) {
        while (services[i].created < services[i].workers) {
            if (pthread_create(&services[i].threads[services[i].created], NULL, serve, &services[i])) goto cleanup;
            ++services[i].created;
            ++service_threads;
        }
    }
    while (sender_threads < sender_count && !start_sender(&senders[sender_threads]))
        ++sender_threads;

cleanup:
    pthread_mutex_lock(&gate);
    while (ready_count < sender_threads || server_ready_count < service_threads)
        pthread_cond_wait(&ready, &gate);
    if (sender_threads != sender_count || time_ns(&start))
        cancelled = 1;
    start += 10 * 1000 * 1000;
    released = 1;
    pthread_cond_broadcast(&ready);
    pthread_mutex_unlock(&gate);
    failed = cancelled;
    for (size_t i = 0; i < sender_threads; ++i)
        failed |= pthread_join(senders[i].thread, NULL) || senders[i].failed;
    for (size_t i = 0; i < sender_count; ++i)
        for (size_t j = 0; j < service_count; ++j)
            if (senders[i].coids[j] != -1)
                failed |= ConnectDetach(senders[i].coids[j]) == -1;
    for (size_t i = 0; i < service_count; ++i)
        if (services[i].channel != -1)
            failed |= ChannelDestroy(services[i].channel) == -1;
    for (size_t i = 0; i < service_count; ++i) {
        for (size_t j = 0; j < services[i].created; ++j)
            failed |= pthread_join(services[i].threads[j], NULL) != 0;
        failed |= services[i].failed;
    }
    for (size_t i = 0; i < service_mutexes; ++i)
        failed |= pthread_mutex_destroy(&services[i].mutex) != 0;
    return failed ? -1 : 0;
}

static int print_bytes(const struct bytes *bytes)
{
    if (!bytes->size)
        return putchar('-') == EOF ? -1 : 0;
    for (size_t i = 0; i < bytes->size; ++i)
        if (printf("%02x", (unsigned)bytes->data[i]) < 0)
            return -1;
    return 0;
}

int dlab_run_stand_ins(int evidence)
{
    evidence_mode = evidence;
    if (read_request() || execute()) {
        fputs("dlab-isolated-replay: invalid stand-in request, unavailable scheduling, or failed transition/IPC\n", stderr);
        return 2;
    }
    if (evidence_mode) {
        if (printf("%s %s %s CLOCK_MONOTONIC 1000000000 %s %s %s %s %s\n", EVIDENCE_PROTOCOL,
                   DLAB_SOURCE, EVIDENCE_TIMER, run_id, scenario_id, arm, plan_sha256, config_sha256) < 0)
            return 2;
    } else if (puts(PROTOCOL) == EOF) {
        return 2;
    }
    for (size_t i = 0; i < operation_count; ++i) {
        const struct operation *op = &operations[i];
        if (printf("%zu %" PRIu64 " %" PRIu64 " ", i, op->actual, op->duration) < 0)
            return 2;
        if (evidence_mode && printf("%" PRIu64 " ", op->wake) < 0)
            return 2;
        if (printf("%ld %" PRIu32 " ", op->status, op->reply.state) < 0 || print_bytes(&op->reply.request) ||
            putchar(' ') == EOF || print_bytes(&op->reply.response) || putchar('\n') == EOF)
            return 2;
    }
    return fflush(stdout) ? 2 : 0;
}
